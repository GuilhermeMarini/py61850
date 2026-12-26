# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Guilherme Marini
#
# This file is part of py61850. It is free software under the GNU Affero
# General Public License v3 or later; see LICENSE. A commercial licence,
# for use in software you do not wish to release under the AGPL, is
# available from the copyright holder -- see COMMERCIAL.md.
"""One IED in two SCL documents: what differs, and what only looks as if it did.

    from py61850.scl import SclDocument, compare_ied

    scd = SclDocument.parse("station.scd")         # the reference
    cid = SclDocument.parse("running.cid")         # what the device serves
    result = compare_ied(scd, cid, ied_a="QPC1_TR1_UPC1")
    for row in result.category("subscriptions"):
        print(row.kind, row.ref, row.verdict, row.fields)

The use it was built for is a relay's running CID against that IED in the
project SCD, and the reason it is more than a diff of two trees is that most
of what a naive diff reports between those two files is not a change. On one
measured pair of exports a naive comparison reported, among its value
differences, 86 of 103 that were the same reference spelled two ways, and 11
of 13 type differences that were the same type under another ``id``.

**What is compared**, in five categories, each row in one of them:

=============== ============================================================
communication   the IED's `ConnectedAP` (its subnetwork and `Address`), and
                the `GSE`/`SMV` address of each of its control blocks
control         `GSEControl`, `SampledValueControl`, `ReportControl`,
                `LogControl`, `SettingControl`, and each `DataSet` with the
                members on one side only
subscriptions   every `ExtRef`, paired by ``intAddr`` -- and by node where an
                address repeats -- with the node it is in; and the
                supervision nodes, `LGOS` and `LSVS`, with everything in them
model           `LN`/`LN0` and `DOI` on one side only or re-described, and
                any node whose `LNodeType` differs in structure
values          `DAI` values outside supervision, and `DAI`/`SDI` on one side
=============== ============================================================

Every row names the object by a 61850 reference **without the IED name**
(``CFG/LLN0.GoCB1``, ``CON/CSWI1.Pos.Oper.ctlVal``, an ExtRef's ``intAddr``),
so the two sides line up when the IEDs are named differently -- a device
running another IED's file, compared against the IED the project expects
there.

**Noise is counted, never hidden, and never hides a change.** Three kinds:

- ``at_shorthand`` -- Edition 2.1 lets ``@`` stand for the IED's own name in
  a value; one side writes ``@CFG``, the other ``R1CFG``. A shorthand that
  expands to something else is a difference.
- ``type_renamed`` -- the same `LNodeType` under another ``id``, compared by
  structure all the way down. A renamed type whose structure differs is a
  ``model`` row, as is one ``id`` meaning two different types.
- ``edition`` -- an attribute the older side's edition does not define, so
  that file could not have written it. Which attributes those are is a
  measured table, not a generated one; see ``_EDITION_ONLY``.

**What the schema itself makes one value is neither a row nor noise**: an
attribute left out and the same attribute written at its schema default
(``_DEFAULTS_ED2``, ``_DEFAULTS_ED1``, ``_TYPE_DEFAULTS``, taken from the
XSD); an ExtRef's ``prefix``/``lnInst``/``srcPrefix``/``srcLNInst`` written
empty and left out; a hexadecimal ``MAC-ADDRESS``, ``APPID`` or ``VLAN-ID`` in
another letter case. A row's ``fields`` still say what each file wrote.

**Under two IED names**, every spelling of an IED's own name is read against
its own side's name -- in a `DAI` value, in an ExtRef's ``iedName``, in a
control block's ``appID``, ``smvID`` and ``rptID`` -- so the two IEDs each
naming itself line up, and one text that names one side's own IED and the
other side's foreign one is a change. An input bound to its own IED is
resolved in its own side's document.

**Short addresses come back in their own bucket, uninterpreted.** A
``sAddr`` value holds a grammar that belongs to whoever wrote the file, so
this module reports that it differs and takes no view on what the difference
means. The caller decides what a short address IS by passing a reader --
the vendor that writes one in its own attribute in one file and in ``sAddr``
in the other is not this package's concern.

**What is not compared:** `Private` elements and anything in a foreign
namespace (vendor material, for vendor libraries, apart from what the
short-address reader reads), `Text`, `Services` and the other capability
declarations, and the IED element's own attributes, which the per-side
:class:`SideSummary` carries instead. A header ``version`` is not a change
signal and is only reported: measured on 32 relays of one station, every
relay's differed from the project's while several had nothing else that did.

Built on the read model -- the logical nodes, control blocks, datasets,
ExtRefs and `Communication` it already resolves -- and on the elements it
exposes for the parts it does not model, the `DOI`/`SDI`/`DAI` instance
values and the raw type declarations. On a 30 MB SCD against a 0.8 MB CID,
with both already parsed, one comparison takes about 50 ms. The type
declarations come from the files compared, so comparing them costs their
number rather than their expansion, and a type nested more than 32 types deep,
or elements nested more than 128 deep, are refused with
:class:`~py61850.errors.SclError`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from ..core.refs import ln_name as _ln_name
from ..errors import SclError
from .data_types import _REFERENCES, _pool
from .document import SclDocument, children_local, strip_ns
from .extref import SERVICE_TYPE, _find_logical_node, source_control_block
from .supervision import SUPERVISION_LN_CLASSES

#: The five categories, in the order a result lists them.
COMPARE_CATEGORIES = ("communication", "control", "subscriptions", "model",
                      "values")

#: The noise kinds, in the order a result lists them.
NOISE_KINDS = ("at_shorthand", "type_renamed", "edition")

# Examples kept per noise kind. The count is always complete; the examples are
# there to let a reader recognise the pattern, and three do that.
_NOISE_EXAMPLES = 3

_EMPTY: dict = {}

# -- the edition rule -------------------------------------------------------
#
# `(element, attribute)` -> the first edition, as `_edition_key` orders them,
# that defines the attribute. When one side carries such an attribute and the
# other does not, and the other's edition is OLDER than this, the absence is
# `edition` noise: that file could not have written it.
#
# **Measured, not generated.** Neither generated table can say which
# attributes exist in which edition: `_content_models` holds element names and
# their order, from 2007B4 alone, and `_nsd_types` holds data-object classes.
# So this table is hand-written, and it rests on two things outside them.
#
# - The corpus: an exporter writing a CID in 2007B with no release drops
#   `pServT` on every input it writes, 19 on one relay, where the project SCD
#   in 2007B4 carries it.
# - A hand check of IEC's own schema packages, which this repository does not
#   ship, element by element -- every element this module compares, the ones
#   declared inside another type's content as well as the named ones.
#   Between 2007B and 2007B4 exactly two elements gain attributes: `tExtRef`
#   the four below, and the `SmvOpts` inside `tSampledValueControl`
#   `synchSourceId`. `IED` aside, whose attributes are summarised rather than
#   compared, nothing else changes, which is why the table is this short.
#
# 2007B4 is the newest edition the table knows. 2007C5 adds `uuid`-style
# attributes to most of these elements and `SmvOpts@sampleMode`, none of which
# is here: a 2007C5 file against an older one shows them as changes.
#
# A value that differs while both sides carry it is a difference whatever the
# editions; only an ABSENCE can be excused, only by the older side, and only
# between two elements both sides have.
_EDITION_ONLY = {
    ("ExtRef", "pServT"): (2007, "B", 4),
    ("ExtRef", "pLN"): (2007, "B", 4),
    ("ExtRef", "pDO"): (2007, "B", 4),
    ("ExtRef", "pDA"): (2007, "B", 4),
    ("SmvOpts", "synchSourceId"): (2007, "B", 4),
}

# -- schema defaults --------------------------------------------------------
#
# `{element: {attribute: default}}` for the attributes, among those this module
# compares, that the schema gives a default. Between two elements both sides
# have, an attribute one of them leaves out is read as its default, so
# writing the default out is not a change. What is REPORTED stays what each
# file wrote, `None` where it wrote nothing; only the comparison reads through
# the default.
#
# **Taken from the XSD**: IEC's schema packages, read by hand like the edition
# table above, every `default` -- and `fixed`, which a validating parser
# supplies the same way -- on the elements below. Each side reads through its
# own edition's table:
#
# - Edition 2 is 2007B and 2007B4, which agree on every default they share;
#   2007B4 adds one, `SmvOpts@synchSourceId`.
# - Edition 1 is 1.7. It declares fewer attributes, and two of the ones it
#   shares with Edition 2 default differently: a `DAI`'s `valKind` is `Set`
#   there and has no default in Edition 2, and `SmvOpts@sampleSynchronized`
#   is `false` there and fixed `true` in Edition 2.
#
# Edition 2 gives a `DAI`'s `valKind` and `valImport` no default while giving
# its `DA`'s and `BDA`'s one, so on an Edition 2 side an instance that leaves
# them out is read as what its type declares: see `_dai_defaults`.
_DEFAULTS_ED2 = {
    "LN": {"desc": ""},
    "LN0": {"desc": ""},
    "DOI": {"desc": ""},
    "SDI": {"desc": ""},
    "DAI": {"desc": ""},
    "DataSet": {"desc": ""},
    "ExtRef": {"desc": ""},
    "GSEControl": {"desc": "", "type": "GOOSE", "fixedOffs": "false",
                   "securityEnable": "None"},
    "SampledValueControl": {"desc": "", "multicast": "true",
                            "smpMod": "SmpPerPeriod", "securityEnable": "None"},
    "ReportControl": {"desc": "", "intgPd": "0", "buffered": "false",
                      "bufTime": "0", "indexed": "true"},
    "LogControl": {"desc": "", "intgPd": "0", "prefix": "", "lnClass": "LLN0",
                   "logEna": "true", "reasonCode": "true", "bufTime": "0"},
    "SettingControl": {"desc": "", "actSG": "1"},
    "TrgOps": {"dchg": "false", "qchg": "false", "dupd": "false",
               "period": "false", "gi": "true"},
    "OptFields": {"seqNum": "false", "timeStamp": "false", "dataSet": "false",
                  "reasonCode": "false", "dataRef": "false", "entryID": "false",
                  "configRef": "false", "bufOvfl": "true"},
    "RptEnabled": {"desc": "", "max": "1"},
    "SmvOpts": {"refreshTime": "false", "sampleSynchronized": "true",
                "sampleRate": "false", "dataSet": "false", "security": "false",
                "timestamp": "false", "synchSourceId": "false"},
    "ClientLN": {"desc": "", "prefix": ""},
}
_DEFAULTS_ED1 = {
    "ExtRef": {"prefix": ""},
    "DAI": {"valKind": "Set"},
    "GSEControl": {"type": "GOOSE"},
    "SampledValueControl": {"multicast": "true"},
    "ReportControl": {"intgPd": "0", "buffered": "false", "bufTime": "0"},
    "LogControl": {"intgPd": "0", "logEna": "true", "reasonCode": "true"},
    "SettingControl": {"actSG": "1"},
    "TrgOps": {"dchg": "false", "qchg": "false", "dupd": "false",
               "period": "false"},
    "OptFields": {"seqNum": "false", "timeStamp": "false", "dataSet": "false",
                  "reasonCode": "false", "dataRef": "false", "entryID": "false",
                  "configRef": "false"},
    "RptEnabled": {"max": "1"},
    "SmvOpts": {"refreshTime": "false", "sampleSynchronized": "false",
                "sampleRate": "false", "security": "false", "dataRef": "false"},
    "ClientLN": {"prefix": ""},
}

# The same, for the type declarations `_Structure` compares. One table serves
# every edition: for each attribute 1.7 declares, all three packages give the
# same default, and the rest are attributes a 1.7 file cannot carry. `desc`
# and `iedType` are not structure, so they are not here.
_TYPE_DEFAULTS = {
    "DO": {"transient": "false"},
    "SDO": {"count": "0"},
    "DA": {"valKind": "Set", "count": "0", "valImport": "false",
           "dchg": "false", "qchg": "false", "dupd": "false"},
    "BDA": {"valKind": "Set", "count": "0", "valImport": "false"},
    "ProtNs": {"type": "8-MMS"},
}

# -- reading a value as the same value --------------------------------------
#
# How `_read_as` reads a value for comparison. The first three are the ways a
# value may name its own IED, which `_read_as` turns into `@`, so that two IEDs
# of different names each naming itself read the same and one text naming two
# different IEDs reads different. The fourth has nothing to do with the IED.
_REF = "reference"    # an object reference: `@`, or the name before a device
_ID = "identifier"    # a control block identifier built on the IED's name
_NAME = "name"        # an `iedName`: the IED's name itself, or `@`
_HEX = "hex"          # a hexadecimal parameter, whatever its letter case

# A control block's identifiers, which a tool builds on the IED's name: on one
# project SCD every `appID` and `smvID`, 51 of them, is the IED name followed
# by `_` and a suffix -- not by a logical device, so `_REF` would not see it.
_CONTROL_READING = {"appID": _ID, "smvID": _ID, "rptID": _ID}
# The `P` types whose values are hexadecimal digits.
_ADDRESS_READING = {"MAC-ADDRESS": _HEX, "APPID": _HEX, "VLAN-ID": _HEX}
_EXT_REF_READING = {"iedName": _NAME}
# The ExtRef attributes an empty value and no value both leave unset, as
# `_data_ref`, `_cb_ref` and `extref._same` already read them.
_EXT_REF_EMPTIES = frozenset({"prefix", "lnInst", "srcPrefix", "srcLNInst"})


def _read_as(kind: str, value: str, side) -> str:
    """``value`` as one ``side`` compares it.

    61850-6 Ed2.1 lets ``@`` stand for the IED's own name: at the start of an
    object reference -- ``@CFG/LLN0.DS1`` in IED ``R1`` is ``R1CFG/LLN0.DS1``
    -- and as a whole ``iedName``. Every spelling of the side's own name is
    read as ``@``:

    - ``_NAME``: the name itself.
    - ``_REF``: the name at the start, when what follows it up to the ``/``
      or the end is the ``inst`` of one of the compared IEDs' logical devices.
      The name alone is not enough, because one IED's name may begin
      another's -- ``R1X`` is not ``R1`` with a device ``X...``. The end counts
      because a reference may name a logical device and nothing in it:
      ``GrRef.setSrcRef`` holds ``@CFG``.
    - ``_ID``: the name at the start, whatever follows -- an identifier is the
      control block's own, so a leading own name is the IED's.

    ``_HEX`` is read upper-cased.
    """
    if kind == _HEX:
        return value.upper()
    if value.startswith("@"):
        return value
    name = side.name
    if kind == _NAME:
        return "@" if value == name else value
    if name and value.startswith(name):
        rest = value[len(name):]
        if kind == _ID or rest.partition("/")[0] in side.ld_insts:
            return "@" + rest
    return value


def _edition_key(doc) -> tuple:
    """``(version, revision, release)`` as a comparable tuple.

    A root with no ``version`` is Edition 1, 2003. A missing release is 0, so
    ``2007B`` sorts before ``2007B4`` -- an Edition 2 file and an Edition 2.1
    file that left its release out are indistinguishable, and the older
    reading is the one that cannot hide a change the newer file made.
    """
    root = doc.root
    try:
        version = int(root.get("version") or 2003)
    except ValueError:
        version = 0
    try:
        release = int(root.get("release") or 0)
    except ValueError:
        release = 0
    return (version, root.get("revision") or "", release)


@dataclass(frozen=True)
class FieldChange:
    """One attribute or value that differs: its name and each side's value.

    ``None`` on a side means that side does not carry it at all, which is
    different from carrying it empty (``""``).
    """

    name: str
    a: str | None
    b: str | None


@dataclass(frozen=True)
class ExtRefSource:
    """Where one input is mapped from, as one side's file says.

    ``ied`` is the ``iedName`` as the file writes it, ``@`` included.
    ``ref`` is the source data, ``LDInst/LNName.DO.DA``, or ``None`` for an
    input bound to a whole control block. ``cb`` is the control block,
    ``LDInst/LNName.CBName``. ``service`` is what the *publishers* document
    says about that control block when it can say -- see :func:`compare_ied`
    -- and otherwise the input's ``serviceType``, else its ``pServT``, which
    restricts the service the input may be bound by. ``desc`` is the input's
    own when it is not empty, and otherwise the publisher's description of
    the source data.
    """

    ied: str
    ref: str | None
    cb: str | None
    service: str | None
    desc: str | None


#: The parts of an :class:`ExtRefSource`, in the order ``changed`` lists them.
_SOURCE_PARTS = ("ied", "cb", "service", "ref", "desc")


@dataclass(frozen=True)
class ExtRefDetail:
    """One input on each side.

    A source of ``None`` is an unmapped input -- a placeholder -- or, when
    ``in_a``/``in_b`` is false, no input of that address at all. ``changed``
    names the parts of the source that differ when both sides are mapped, in
    the order ``ied``, ``cb``, ``service``, ``ref``, ``desc``, and is ``None``
    when either side is not. Each side's own IED name and ``@`` are one
    ``ied``; a ``service`` read from ``pServT`` alone does not differ from
    none in a file whose edition could not write ``pServT``.

    The logical node an input is in is a field of its row, ``LN``, each
    side's ``LDInst/LNName``: on a row of one side, and on a row of two when
    the input moved.
    """

    a: ExtRefSource | None
    b: ExtRefSource | None
    changed: tuple[str, ...] | None
    in_a: bool
    in_b: bool


@dataclass(frozen=True)
class DataSetDetail:
    """What differs between two datasets' members.

    Members are spelled ``LDInst/LNName.DO.DA [FC]``. ``reordered`` is true
    when the members both sides carry are in a different order: a GOOSE frame
    carries its dataset in member order and a subscriber decodes by position,
    so order is part of a dataset.
    """

    only_a: tuple[str, ...] = ()
    only_b: tuple[str, ...] = ()
    count_a: int = 0
    count_b: int = 0
    reordered: bool = False


@dataclass(frozen=True)
class LnTypeDetail:
    """What differs between two `LNodeType` structures, by data object.

    ``changed`` names the data objects both types declare whose structure
    differs anywhere beneath them. ``reordered`` is true when the data objects
    the two share are declared in a different order -- which changes the
    order of an MMS structure, so it is a difference even when nothing else is.
    """

    id_a: str | None
    id_b: str | None
    only_a: tuple[str, ...] = ()
    only_b: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    reordered: bool = False


@dataclass(frozen=True)
class Difference:
    """One row of a comparison.

    ``category`` is one of :data:`COMPARE_CATEGORIES`. ``kind`` is the SCL
    element the row is about (``GSE``, ``DataSet``, ``ExtRef``, ``DAI``...),
    or ``lnType`` for a structural type difference. ``verdict`` is
    ``"different"``, ``"only_a"`` or ``"only_b"``.

    ``fields`` are the attributes and values that differ; on a one-sided row
    they are what the present side carries, the absent side ``None``.
    ``detail`` is set for three kinds: :class:`ExtRefDetail` on every
    ``ExtRef`` row, :class:`DataSetDetail` on every ``DataSet`` row and
    :class:`LnTypeDetail` on every ``lnType`` row.
    """

    category: str
    kind: str
    ref: str
    verdict: str
    fields: tuple[FieldChange, ...] = ()
    detail: ExtRefDetail | DataSetDetail | LnTypeDetail | None = None


@dataclass(frozen=True)
class ShortAddressDifference:
    """A short address that differs, as the caller's reader read it on each side.

    Uninterpreted. The grammar inside a short address belongs to whoever wrote
    the file, so whether ``db:GBFO1`` against ``db:GBFO2`` is a renumbering or
    a remapped input is a vendor library's question, not this package's.
    """

    ref: str
    a: str | None
    b: str | None


@dataclass(frozen=True)
class NoiseExample:
    """One instance of a noise kind: where, which field, and each side's spelling."""

    ref: str
    name: str
    a: str | None
    b: str | None


@dataclass(frozen=True)
class Noise:
    """A kind of difference that is not a change, counted, with a few examples."""

    kind: str
    count: int
    examples: tuple[NoiseExample, ...] = ()


@dataclass(frozen=True)
class SideSummary:
    """Who wrote one side, when, and to which edition of the schema.

    ``header_*`` and ``tool_id`` are the `Header`'s -- the exporting tool's
    own bookkeeping. ``scl_version``/``scl_revision``/``scl_release`` are the
    `SCL` root's, which is where the standard puts the schema edition.
    ``last_when``/``last_who`` are the last `History`/`Hitem`'s, ``None`` when
    the file keeps no history.
    """

    ied_name: str
    ied_type: str | None
    manufacturer: str | None
    config_version: str | None
    header_id: str | None
    header_version: str | None
    header_revision: str | None
    tool_id: str | None
    scl_version: str | None
    scl_revision: str | None
    scl_release: str | None
    last_when: str | None
    last_who: str | None

    @property
    def edition(self) -> str | None:
        """``"2007B4"``, ``"2007B"``, ... or ``None`` when the root says nothing."""
        if not self.scl_version:
            return None
        return f"{self.scl_version}{self.scl_revision or ''}{self.scl_release or ''}"


@dataclass(frozen=True)
class IedComparison:
    """The answer of :func:`compare_ied`.

    ``differences`` are ordered by category, in :data:`COMPARE_CATEGORIES`
    order, then by ``ref``. ``short_addresses`` are ordered by ``ref``.
    ``noise`` holds one :class:`Noise` per kind that occurred, in
    :data:`NOISE_KINDS` order; a kind with nothing to count is absent.
    """

    a: SideSummary
    b: SideSummary
    differences: tuple[Difference, ...] = ()
    short_addresses: tuple[ShortAddressDifference, ...] = ()
    noise: tuple[Noise, ...] = ()

    def category(self, name: str) -> tuple[Difference, ...]:
        """The differences of one category, in result order."""
        return tuple(d for d in self.differences if d.category == name)


def compare_ied(a: SclDocument, b: SclDocument, *, ied_a: str,
                ied_b: str | None = None,
                short_address: Callable[[ET.Element], str | None] | None = None,
                publishers: SclDocument | None = None) -> IedComparison:
    """Compare IED ``ied_a`` of document ``a`` with IED ``ied_b`` of ``b``.

    ``a`` is the reference -- the project SCD -- and ``b`` the device's file;
    both are :class:`~py61850.scl.SclDocument`. Nothing in either is changed.

    ``ied_b`` defaults to ``ied_a``. The names differ when a device runs
    another IED's file and is compared against the IED the project expects
    there; no row's ``ref`` carries the name, so the two still line up, and
    anything naming its own IED -- by name or by ``@`` -- is read against its
    own side's name.

    ``short_address(element) -> str | None`` reads the short address of a
    `DAI`, an `SDI`, or a template `DA`/`BDA`. It defaults to the ``sAddr``
    attribute; a vendor library passes its own when the vendor writes the
    address somewhere else in some files.

    ``publishers`` is the document an ExtRef's source is resolved in, for
    BOTH sides: which kind of control block it names, so which service, and
    the source data's description when the input carries none. It defaults
    to ``a``, because a device's CID never contains its publishers. An input
    bound to its own IED is the exception, resolved in its own side's
    document.

    Raises :class:`~py61850.errors.SclError` when either IED is not in its
    document, when a type either IED's nodes compare by nests more than
    32 types deep, or when elements it compares nest more than 128 deep.
    """
    if ied_b is None:
        ied_b = ied_a
    side_a = _ied(a, ied_a, "a")
    side_b = _ied(b, ied_b, "b")
    reader = short_address or _s_addr
    # One table of canonical forms for both documents, so equal structures
    # are one token whichever document they came from.
    forms: dict = {}
    ld_insts = frozenset(ld.inst for ied in (side_a, side_b)
                         for ld in ied.ldevices())
    run = _Run(_Side(side_a, _Structure(a, reader, forms), ld_insts),
               _Side(side_b, _Structure(b, reader, forms), ld_insts),
               reader, publishers if publishers is not None else a)
    run.communication()
    run.instances()
    run.subscriptions()
    order = {name: i for i, name in enumerate(COMPARE_CATEGORIES)}
    rows = sorted(run.rows, key=lambda d: (order[d.category], d.ref, d.kind))
    return IedComparison(a=_summary(a, side_a), b=_summary(b, side_b),
                         differences=tuple(rows),
                         short_addresses=tuple(sorted(run.short_addresses,
                                                      key=lambda s: s.ref)),
                         noise=run.noise_records())


class _Side:
    """One side of a comparison: its IED, its document, and how its file reads.

    ``ld_insts`` are BOTH IEDs' logical devices, so that `_read_as` reads one
    text the same way on either side when the two IEDs share a name.
    """

    def __init__(self, ied, types, ld_insts):
        self.ied = ied
        self.name = ied.name
        self.document = ied.document
        self.edition = _edition_key(ied.document)
        self.defaults = _DEFAULTS_ED1 if self.edition < (2007,) else _DEFAULTS_ED2
        self.types = types
        self.ld_insts = ld_insts


class _Run:
    """The state of one comparison: both sides, and the rows found so far."""

    def __init__(self, a, b, short_address, publishers):
        self.a = a
        self.b = b
        self.short_address = short_address
        self.publishers = publishers
        self._published: dict = {}
        self.rows: list[Difference] = []
        self.short_addresses: list[ShortAddressDifference] = []
        self._noise: dict[str, list[NoiseExample]] = {}

    def add(self, category, kind, ref, verdict, fields=(), detail=None):
        self.rows.append(Difference(category, kind, ref, verdict,
                                    tuple(fields), detail))

    def noise(self, kind, ref, name, a, b):
        self._noise.setdefault(kind, []).append(NoiseExample(ref, name, a, b))

    def noise_records(self) -> tuple:
        out = []
        for kind in NOISE_KINDS:
            found = self._noise.get(kind)
            if found:
                found.sort(key=lambda e: (e.ref, e.name))
                out.append(Noise(kind, len(found),
                                 tuple(found[:_NOISE_EXAMPLES])))
        return tuple(out)

    # -- comparing values ----------------------------------------------------

    def _fields(self, ref, values_a, values_b, defaults_a=_EMPTY,
                defaults_b=_EMPTY, reading=_EMPTY,
                empties=frozenset()) -> list[FieldChange]:
        """``FieldChange`` for every name whose value differs, by name.

        Reported as each file wrote it, ``None`` where it wrote nothing, and
        compared as read: a name in ``empties`` is unset both when a side
        leaves it out and when it writes it empty, whatever either edition's
        defaults say; any other name a side leaves out takes that side's
        ``defaults``; a name in ``reading`` is compared through
        :func:`_read_as`. The IED's own name
        written two ways is then one value, counted as ``at_shorthand``
        noise when one side writes ``@``; one text naming two different IEDs
        is two values, so a change.
        """
        out = []
        for name in sorted(values_a.keys() | values_b.keys()):
            va, vb = values_a.get(name), values_b.get(name)
            kind = reading.get(name)
            if va == vb and kind is None:
                continue
            if name in empties:
                ea, eb = va or None, vb or None
            else:
                ea = defaults_a.get(name) if va is None else va
                eb = defaults_b.get(name) if vb is None else vb
            if kind is not None and ea is not None and eb is not None:
                if _read_as(kind, ea, self.a) != _read_as(kind, eb, self.b):
                    out.append(FieldChange(name, va, vb))
                elif va != vb and "@" in (ea[:1], eb[:1]):
                    self.noise("at_shorthand", ref, name, va, vb)
            elif ea != eb:
                out.append(FieldChange(name, va, vb))
        return out

    def _attribute_fields(self, ref, el_a, el_b, skip=frozenset(),
                          defaults_a=None, defaults_b=None, reading=_EMPTY,
                          empties=frozenset()) -> list[FieldChange]:
        """The standard attributes that differ between two elements, by name.

        Either element may be ``None``, and then every attribute of the other
        is a change, as written. Between two elements, an attribute one
        leaves out takes ``defaults_a``/``defaults_b`` when given, and
        otherwise the schema default for its element in that side's edition.
        """
        values_a, values_b = _attributes(el_a, skip), _attributes(el_b, skip)
        if el_a is None or el_b is None:
            return self._fields(ref, values_a, values_b)
        if defaults_a is None:
            defaults_a = self.a.defaults.get(strip_ns(el_a.tag), _EMPTY)
        if defaults_b is None:
            defaults_b = self.b.defaults.get(strip_ns(el_b.tag), _EMPTY)
        return self._fields(ref, values_a, values_b, defaults_a, defaults_b,
                            reading, empties)

    def _flat_fields(self, ref, tag, el_a, el_b, skip=frozenset()):
        """Two control blocks, flattened -- see :func:`_flatten` -- and
        compared field by field, with the edition rule applied."""
        both = el_a is not None and el_b is not None
        defaults_a: dict = {}
        defaults_b: dict = {}
        values_a = _flatten(el_a, skip, table=self.a.defaults,
                            defaults=defaults_a if both else None)
        values_b = _flatten(el_b, skip, table=self.b.defaults,
                            defaults=defaults_b if both else None)
        fields = self._fields(ref, values_a, values_b, defaults_a, defaults_b,
                              _CONTROL_READING)
        return self._excuse_edition(ref, tag, fields) if both else fields

    def _excuse_edition(self, ref, tag, fields) -> list[FieldChange]:
        """``fields`` less the absences the older side's edition explains,
        each of which is counted as ``edition`` noise instead.

        A flattened name is looked up by the element it is on --
        ``SmvOpts.synchSourceId`` on `SmvOpts` -- and any other on ``tag``.
        """
        out = []
        for field in fields:
            element, _, attribute = field.name.rpartition(".")
            first = _EDITION_ONLY.get((element.rpartition(".")[2] or tag,
                                       attribute))
            if first is not None and (field.a is None) != (field.b is None):
                missing = self.a if field.a is None else self.b
                if missing.edition < first:
                    self.noise("edition", ref, field.name, field.a, field.b)
                    continue
            out.append(field)
        return out

    # -- communication -------------------------------------------------------

    def communication(self):
        """The IED's access points on each side, and its GSE/SMV addresses.

        Each side is looked up under its OWN IED name, so a comparison of two
        differently named IEDs compares their addresses rather than reporting
        both access points missing. A hexadecimal parameter -- ``MAC-ADDRESS``,
        ``APPID``, ``VLAN-ID`` -- is compared without letter case.
        """
        aps_a = _connected_aps(self.a.ied)
        aps_b = _connected_aps(self.b.ied)
        for name in sorted(aps_a.keys() | aps_b.keys()):
            ap_a, ap_b = aps_a.get(name), aps_b.get(name)
            fields = self._fields(name, _ap_values(ap_a), _ap_values(ap_b),
                                  reading=_ADDRESS_READING)
            if ap_a is None or ap_b is None or fields:
                self.add("communication", "ConnectedAP", name,
                         _verdict(ap_a, ap_b), fields)
        blocks_a = _control_block_addresses(aps_a)
        blocks_b = _control_block_addresses(aps_b)
        for key in sorted(blocks_a.keys() | blocks_b.keys()):
            kind, ld_inst, cb_name = key
            ref = f"{ld_inst}/LLN0.{cb_name}"
            block_a, block_b = blocks_a.get(key), blocks_b.get(key)
            fields = self._fields(ref, _block_values(block_a),
                                  _block_values(block_b),
                                  reading=_ADDRESS_READING)
            if block_a is None or block_b is None or fields:
                self.add("communication", kind, ref,
                         _verdict(block_a, block_b), fields)

    # -- subscriptions -------------------------------------------------------

    def subscriptions(self):
        """Every input of the IED, paired by ``intAddr``.

        An engineering tool writes every input a device offers, mapped or
        not, so "mapped only on the device" is a source on one side over a
        placeholder on the other -- not an input present on one side.

        An input belongs to a logical node, and one that moved to another
        carries an ``LN`` field. An ``intAddr`` that repeats, on either side,
        is paired by address AND node -- ``"VB001 in CFG/GGIO1"`` -- since
        the address alone no longer says which input is which.
        """
        listed_a, listed_b = _ext_refs(self.a.ied), _ext_refs(self.b.ied)
        repeated = _repeated(listed_a) | _repeated(listed_b)
        refs_a = self._keyed(listed_a, repeated, self.a)
        refs_b = self._keyed(listed_b, repeated, self.b)
        for key in sorted(refs_a.keys() | refs_b.keys()):
            ln_a, ext_a = refs_a.get(key, (None, None))
            ln_b, ext_b = refs_b.get(key, (None, None))
            source_a, via_a = self._source(ext_a, self.a)
            source_b, via_b = self._source(ext_b, self.b)
            fields = self._attribute_fields(
                key, _element(ext_a), _element(ext_b), {"intAddr"},
                reading=_EXT_REF_READING, empties=_EXT_REF_EMPTIES)
            if ln_a != ln_b:
                fields.insert(0, FieldChange("LN", ln_a, ln_b))
            changed = None
            if ext_a is None or ext_b is None:
                verdict = _verdict(ext_a, ext_b)
            else:
                fields = self._excuse_edition(key, "ExtRef", fields)
                if source_a is None and source_b is None:
                    if not fields:
                        continue
                    verdict = "different"
                elif source_a is None or source_b is None:
                    verdict = _verdict(source_a, source_b)
                else:
                    changed = tuple(
                        part for part in _SOURCE_PARTS
                        if self._source_part_differs(part, source_a, source_b,
                                                     via_a, via_b))
                    if not changed and not fields:
                        continue
                    verdict = "different"
            self.add("subscriptions", "ExtRef", key, verdict, fields,
                     ExtRefDetail(source_a, source_b, changed,
                                  ext_a is not None, ext_b is not None))

    def _keyed(self, listed, repeated, side) -> dict:
        """``{key: (LN ref, ExtRef)}`` for one side's inputs.

        The key is the ``intAddr``, and the address and node when the address
        is in ``repeated``. An input with no address -- legal, and 304 of one
        reference station's 15,835 -- is keyed by its node and its source,
        its own IED read as ``@``, because that is all that identifies it.
        What still repeats is paired in document order, the second
        occurrence keyed ``"... #2"``.
        """
        out: dict = {}
        seen: dict = {}
        for ln_ref, ext in listed:
            if ext.int_addr:
                base = (f"{ext.int_addr} in {ln_ref}"
                        if ext.int_addr in repeated else ext.int_addr)
            else:
                ied = _read_as(_NAME, ext.ied_name or "", side)
                base = f"{ln_ref} <- {ied}:{_data_ref(ext) or _cb_ref(ext)}"
            seen[base] = seen.get(base, 0) + 1
            out[base if seen[base] == 1 else f"{base} #{seen[base]}"] = (ln_ref, ext)
        return out

    def _source_part_differs(self, part, source_a, source_b, via_a, via_b):
        """Whether one part of two mapped sources differs.

        ``ied`` is read through :func:`_read_as`: an input bound to its own
        IED names it under each side's own name. A ``service`` read from
        ``pServT`` alone -- ``via_a``/``via_b`` -- has nothing to differ from
        in a file whose edition could not write ``pServT``.
        """
        if part == "ied":
            return (_read_as(_NAME, source_a.ied, self.a)
                    != _read_as(_NAME, source_b.ied, self.b))
        if part == "service" and source_a.service != source_b.service:
            first = _EDITION_ONLY[("ExtRef", "pServT")]
            if ((via_a and source_b.service is None and self.b.edition < first)
                    or (via_b and source_a.service is None
                        and self.a.edition < first)):
                return False
        return getattr(source_a, part) != getattr(source_b, part)

    def _source(self, ext, side):
        """``(source, via pServT)`` for one input: its source, or ``None``
        for a placeholder or no input, and whether the source's service was
        read from ``pServT`` alone."""
        if ext is None or not ext.ied_name:
            return None, False
        own = _read_as(_NAME, ext.ied_name, side) == "@"
        key = ((side if own else None),
               *(ext.element.get(name) for name in _SOURCE_ATTRIBUTES))
        if key not in self._published:
            self._published[key] = self._resolve(ext, side if own else None)
        service, desc = self._published[key]
        declared = service if service is not None else ext.service_type
        p_serv_t = ext.element.get("pServT")
        return ExtRefSource(
            ied=ext.ied_name, ref=_data_ref(ext), cb=_cb_ref(ext),
            service=declared if declared is not None else p_serv_t,
            desc=ext.desc or desc), declared is None and p_serv_t is not None

    def _resolve(self, ext, own):
        """``(service, desc)`` for a source.

        Looked up in the *publishers* document, or -- for an input bound to
        its own IED, ``own`` -- in that side's own document under that side's
        name: there the name may belong to an unrelated IED.
        """
        doc = own.document if own is not None else self.publishers
        name = own.name if own is not None else ext.ied_name
        element = ext.element
        if element.get("iedName") != name:
            # `@`: the lookups find the publisher by its name.
            element = ET.Element(element.tag, {**element.attrib, "iedName": name})
        service = desc = None
        block = source_control_block(doc, element)
        if block is not None:
            service = SERVICE_TYPE.get(strip_ns(block.tag))
        publisher = doc.ied(name)
        if publisher is not None and ext.do_name:
            node = _find_logical_node(publisher.element, ext.ld_inst, ext.prefix,
                                      ext.ln_class, ext.ln_inst)
            if node is not None:
                first = ext.do_name.split(".")[0]
                doi = next((d for d in children_local(node, "DOI")
                            if d.get("name") == first), None)
                if doi is not None:
                    desc = doi.get("desc")
        return service, desc

    # -- the instance tree ---------------------------------------------------

    def instances(self):
        """Every logical node, and what hangs off it: its type, its control
        blocks and datasets, and its `DOI`/`SDI`/`DAI` instances.

        A supervision node's rows all go to ``subscriptions``: they belong to
        the subscription they supervise. Everywhere else a node and its
        `DOI`s are ``model`` and the attribute instances ``values``. Only the
        type comparison is ``model`` for every node.
        """
        lns_a, lns_b = _logical_nodes(self.a.ied), _logical_nodes(self.b.ied)
        for ref in sorted(lns_a.keys() | lns_b.keys()):
            ln_a, ln_b = lns_a.get(ref), lns_b.get(ref)
            classes = {ln.ln_class for ln in (ln_a, ln_b) if ln is not None}
            category = ("subscriptions"
                        if classes.intersection(SUPERVISION_LN_CLASSES)
                        else "model")
            if ln_a is None or ln_b is None:
                self.add(category, "LN", ref, _verdict(ln_a, ln_b),
                         self._attribute_fields(ref, _element(ln_a),
                                                _element(ln_b), _LN_IDENTITY))
                continue
            changes = self._attribute_fields(ref, ln_a.element, ln_b.element,
                                             _LN_IDENTITY | {"lnType"})
            if changes:
                self.add(category, "LN", ref, "different", changes)
            self._ln_type(ref, ln_a.ln_type, ln_b.ln_type)
            self._controls(ref, ln_a, ln_b)
            values = ("subscriptions" if category == "subscriptions"
                      else "values")
            self._data_objects(ref, ln_a, ln_b, category, values)

    def _controls(self, ln_ref, ln_a, ln_b):
        """Control blocks, datasets and the `SettingControl` of one node."""
        blocks_a = {(cb.kind, name): cb for name, cb in ln_a.control_blocks.items()}
        blocks_b = {(cb.kind, name): cb for name, cb in ln_b.control_blocks.items()}
        for key in sorted(blocks_a.keys() | blocks_b.keys()):
            kind, name = key
            ref = f"{ln_ref}.{name}"
            block_a, block_b = blocks_a.get(key), blocks_b.get(key)
            fields = self._flat_fields(ref, kind, _element(block_a),
                                       _element(block_b), _NAME_IDENTITY)
            if block_a is None or block_b is None or fields:
                self.add("control", kind, ref, _verdict(block_a, block_b), fields)
        sets_a, sets_b = ln_a.data_sets, ln_b.data_sets
        for name in sorted(sets_a.keys() | sets_b.keys()):
            ref = f"{ln_ref}.{name}"
            set_a, set_b = sets_a.get(name), sets_b.get(name)
            members_a = [_member(f) for f in set_a.fcdas] if set_a else []
            members_b = [_member(f) for f in set_b.fcdas] if set_b else []
            if set_a is not None and set_b is not None:
                fields = self._fields(ref, _desc(set_a), _desc(set_b),
                                      self.a.defaults.get("DataSet", _EMPTY),
                                      self.b.defaults.get("DataSet", _EMPTY))
                if members_a == members_b and not fields:
                    continue
            else:
                fields = self._fields(ref, _desc(set_a), _desc(set_b))
            shared_a = [m for m in members_a if m in members_b]
            shared_b = [m for m in members_b if m in members_a]
            detail = DataSetDetail(
                only_a=tuple(m for m in members_a if m not in members_b),
                only_b=tuple(m for m in members_b if m not in members_a),
                count_a=len(members_a), count_b=len(members_b),
                reordered=shared_a != shared_b)
            self.add("control", "DataSet", ref, _verdict(set_a, set_b),
                     fields, detail)
        setting_a = next(children_local(ln_a.element, "SettingControl"), None)
        setting_b = next(children_local(ln_b.element, "SettingControl"), None)
        ref = f"{ln_ref}.SettingControl"
        fields = self._flat_fields(ref, "SettingControl", setting_a, setting_b)
        if fields or (setting_a is None) != (setting_b is None):
            self.add("control", "SettingControl", ref,
                     _verdict(setting_a, setting_b), fields)

    def _ln_type(self, ref, id_a, id_b):
        """Two nodes' types, compared by what they declare and not by ``id``.

        An exporter is free to rename every type on the way out, and one does
        -- in both directions, and swapping two ids outright. Equal structure
        under another id is ``type_renamed`` noise; any structural difference
        is a ``model`` row, whatever the ids say.
        """
        if self.a.types.of("LNodeType", id_a) == self.b.types.of("LNodeType", id_b):
            if id_a != id_b:
                self.noise("type_renamed", ref, "lnType", id_a, id_b)
            return
        dos_a = self.a.types.data_objects(id_a)
        dos_b = self.b.types.data_objects(id_b)
        shared_a = [name for name in dos_a if name in dos_b]
        shared_b = [name for name in dos_b if name in dos_a]
        detail = LnTypeDetail(
            id_a, id_b,
            only_a=tuple(name for name in dos_a if name not in dos_b),
            only_b=tuple(name for name in dos_b if name not in dos_a),
            changed=tuple(name for name in shared_a
                          if dos_a[name] != dos_b[name]),
            reordered=shared_a != shared_b)
        fields = [FieldChange("lnType", id_a, id_b)] if id_a != id_b else []
        self.add("model", "lnType", ref, "different", fields, detail)

    def _data_objects(self, ln_ref, ln_a, ln_b, category, values):
        dois_a = _named(ln_a.element, ("DOI",))
        dois_b = _named(ln_b.element, ("DOI",))
        for key in sorted(dois_a.keys() | dois_b.keys()):
            doi_a, doi_b = dois_a.get(key), dois_b.get(key)
            ref = f"{ln_ref}.{key[1]}"
            changes = self._attribute_fields(ref, doi_a, doi_b, _NAME_IDENTITY)
            if doi_a is None or doi_b is None:
                self.add(category, "DOI", ref, _verdict(doi_a, doi_b), changes)
                continue
            if changes:
                self.add(category, "DOI", ref, "different", changes)
            self._instances(ref, doi_a, doi_b, values,
                            (ln_a.ln_type, doi_a.get("name")),
                            (ln_b.ln_type, doi_b.get("name")))

    def _instances(self, parent_ref, el_a, el_b, category, path_a, path_b,
                   level=1):
        """The `SDI`/`DAI` instances under two matching parents, recursively.

        ``path_a``/``path_b`` name each parent from its node's `LNodeType`
        down -- ``(lnType, DOI name, SDI name...)`` -- which is how a `DAI`
        that leaves ``valKind``/``valImport`` out finds the `DA` or `BDA` it
        reads them from (:meth:`_Structure.at`). Only then: a `DAI` whose
        attributes both sides write has nothing to read from its type.

        ``level`` is how deep the children are below the `DOI`; past
        :data:`_MAX_ELEMENT_DEPTH` the comparison raises
        :class:`~py61850.errors.SclError`.
        """
        if level > _MAX_ELEMENT_DEPTH:
            raise _too_nested(strip_ns((el_a if el_a is not None else el_b).tag))
        kids_a = _named(el_a, ("SDI", "DAI"))
        kids_b = _named(el_b, ("SDI", "DAI"))
        for key in sorted(kids_a.keys() | kids_b.keys()):
            tag, name = key
            ref = f"{parent_ref}.{name}"
            kid_a, kid_b = kids_a.get(key), kids_b.get(key)
            if kid_a is None or kid_b is None:
                changes = self._attribute_fields(ref, kid_a, kid_b, _INSTANCE_SKIP)
                if tag == "DAI":
                    changes += self._value_changes(ref, kid_a, kid_b)
                address = self.short_address(
                    kid_a if kid_a is not None else kid_b)
                if address is not None:
                    changes.append(FieldChange(
                        "sAddr", address if kid_a is not None else None,
                        address if kid_b is not None else None))
                self.add(category, tag, ref, _verdict(kid_a, kid_b), changes)
                continue
            below_a = (*path_a, kid_a.get("name"))
            below_b = (*path_b, kid_b.get("name"))
            if tag == "DAI":
                defaults_a = defaults_b = _EMPTY
                if kid_a.attrib.keys() != kid_b.attrib.keys():
                    defaults_a = _dai_defaults(self.a, self.a.types.at(below_a))
                    defaults_b = _dai_defaults(self.b, self.b.types.at(below_b))
                changes = self._attribute_fields(ref, kid_a, kid_b, _INSTANCE_SKIP,
                                                 defaults_a, defaults_b)
                changes += self._value_changes(ref, kid_a, kid_b)
            else:
                changes = self._attribute_fields(ref, kid_a, kid_b, _INSTANCE_SKIP)
            address_a = self.short_address(kid_a)
            address_b = self.short_address(kid_b)
            if address_a != address_b:
                self.short_addresses.append(
                    ShortAddressDifference(ref, address_a, address_b))
            if changes:
                self.add(category, tag, ref, "different", changes)
            if tag == "SDI":
                self._instances(ref, kid_a, kid_b, category, below_a, below_b,
                                level + 1)

    def _value_changes(self, ref, dai_a, dai_b) -> list[FieldChange]:
        """The `Val` differences of one `DAI`, one field per setting group.

        Read as object references (:func:`_read_as`): a value that differs
        only because one side writes Edition 2.1's ``@`` for its own IED name,
        and the other the name itself, is the same value, counted as
        ``at_shorthand`` noise; under two IED names, the same text naming
        one side's own IED and the other side's foreign one is a change.
        """
        vals_a, vals_b = _vals(dai_a), _vals(dai_b)
        return self._fields(ref, vals_a, vals_b, reading=dict.fromkeys(
            vals_a.keys() | vals_b.keys(), _REF))


# The two `DAI` attributes Edition 2 gives no default, leaving them to the type.
_INHERITED = ("valKind", "valImport")


def _dai_defaults(side, member) -> dict:
    """What a `DAI` that leaves an attribute out is read as, on one side.

    Its edition's defaults; and on an Edition 2 side, for ``valKind`` and
    ``valImport``, what its `DA` or `BDA` -- ``member`` -- declares, or that
    element's own default. A `DAI` whose type does not resolve gets only the
    edition's, so an absence there stays an absence.
    """
    table = side.defaults.get("DAI", _EMPTY)
    if member is None or side.edition < (2007,):
        return table
    declared = _TYPE_DEFAULTS.get(strip_ns(member.tag), _EMPTY)
    out = dict(table)
    for name in _INHERITED:
        value = member.get(name) or declared.get(name)
        if name not in out and value is not None:
            out[name] = value
    return out


# `(child element, bType)` -> the kind of template its `type` names. Derived
# from `data_types`' own table, so the two never disagree about what a `type`
# attribute refers to.
_TYPE_REFERENCES = {(child, btype): kind
                    for entries in _REFERENCES.values()
                    for child, _attribute, kind, btype in entries}

# What a type's `id` is called, what a reader writes beside it, and what an
# exporter stamps on it: none of these is structure.
_NOT_STRUCTURE = frozenset({"id", "desc", "iedType", "sAddr"})


#: How many types deep a type may nest, from an `LNodeType` down, before a
#: comparison refuses it. The type declarations come from the files compared,
#: and without a cap a crafted chain of types would exhaust the stack. Measured
#: on one project SCD, the deepest of its 400 `LNodeType`s is 5 -- `LNodeType`,
#: `DOType`, two `DAType`s and an `EnumType` -- and so is its CID's.
_MAX_TYPE_DEPTH = 32

#: How many elements deep a comparison follows nested elements before it
#: refuses: `SDI`s below a `DOI`, a control block's children below it, and a
#: type's elements below its `LNodeType`, through every type they reference.
#: Like the types, the nesting comes from the files compared, and each level is
#: a frame of recursion. Measured on one project SCD and one relay's CID, a
#: whole document is 11 elements deep, a `DOI` holds 4 levels, a control block
#: 3, and an `LNodeType` reaches 9 through its types. The cap also stays clear
#: of the 63 a chain of types at :data:`_MAX_TYPE_DEPTH` reaches.
_MAX_ELEMENT_DEPTH = 128

# The elements a type declares its members with.
_MEMBERS = frozenset({"DO", "SDO", "DA", "BDA"})


class _Structure:
    """The structure of one document's types, as comparable tokens.

    A type's canonical form is its element with every ``id`` replaced by the
    canonical form of what it names, all the way down. Two types are the same
    when their forms are equal, whatever either was called.

    **A form is a token**: a small integer, from a table of forms both
    documents of a comparison share. A form holds its children's and its
    referenced types' tokens rather than the forms themselves, so building
    one costs the size of one element and comparing two costs nothing, and
    equal structures from the two documents are one token. Without that, a
    type that holds two members of the next type, forty levels down, is a
    tree of 2**40 leaves to compare -- and the declarations come from the
    files compared. Each type is built once per document and the work is
    linear in their number; a type nested more than :data:`_MAX_TYPE_DEPTH`
    types deep, or elements nested past :data:`_MAX_ELEMENT_DEPTH` through
    them, raise :class:`~py61850.errors.SclError`.

    **Left out**, because none of it changes what a type declares: ``id``,
    ``desc``, ``LNodeType@iedType``, `Text`, `Private`, comments, any
    attribute or element in a foreign namespace, and an attribute written at
    its schema default (:data:`_TYPE_DEFAULTS`), which is the same type as one
    that leaves it out. **Kept**, because each of them does: every other
    standard attribute (``fc``, ``bType``, ``count``, the trigger options,
    ``valKind``...), the `Val` defaults a type declares, `ProtNs`, and the
    ORDER of children -- a `BDA` sequence is the order an MMS structure is
    encoded in.

    A `DA`'s or `BDA`'s ``sAddr`` is read through the caller's
    ``short_address``, as an instance's is, so a vendor that writes its short
    address in its own attribute in one file and in ``sAddr`` in the other is
    not reported as having changed every type that carries one. Unlike an
    instance's, a template short address that differs is a structural
    difference: the type does not say which instance it will be read for.
    """

    def __init__(self, doc, short_address, forms):
        self._pool = _pool(doc.root)
        self._short_address = short_address
        self._forms = forms
        self._memo: dict = {}
        self._members: dict = {}
        self._depth = 0
        self._nesting = 0

    def of(self, kind, id_) -> int:
        """The token of type ``id_`` of ``kind``."""
        return self._resolve(kind, id_)[0]

    def at(self, path):
        """The `DO`, `SDO`, `DA` or `BDA` a path of names reaches, or ``None``.

        ``path`` is ``(LNodeType id, DO name, SDO or DA name..., BDA name...)``,
        an instance's names from its node's type down.
        """
        container = self._pool.get(("LNodeType", path[0]))
        found = None
        for name in path[1:]:
            found, container = self.member(container, name)
        return found

    def member(self, container, name):
        """``(element, its type)`` for the `DO`/`SDO`/`DA`/`BDA` ``name`` in a
        type declaration.

        The second is the `DOType` or `DAType` the member is of, ``None``
        for any other; both are ``None`` when ``container`` is, or declares no
        such member.
        """
        if container is None:
            return None, None
        members = self._members.get(container)
        if members is None:
            members = {}
            for child in container:
                if strip_ns(child.tag) in _MEMBERS:
                    members.setdefault(child.get("name"), child)
            self._members[container] = members
        child = members.get(name)
        if child is None:
            return None, None
        kind = _TYPE_REFERENCES.get((strip_ns(child.tag), child.get("bType")))
        if kind not in ("DOType", "DAType"):
            return child, None
        return child, self._pool.get((kind, child.get("type")))

    def data_objects(self, id_) -> dict:
        """``{DO name: token}`` for an `LNodeType`, in declared order."""
        el = self._pool.get(("LNodeType", id_))
        if el is None:
            return {}
        return {do.get("name") or "": self._node(do)[0]
                for do in children_local(el, "DO")}

    def _intern(self, form) -> int:
        return self._forms.setdefault(form, len(self._forms))

    def _resolve(self, kind, id_):
        """``(token, height, below)`` for one type: its height is the number
        of types from it down to the deepest it reaches, itself included, and
        ``below`` how many elements deep its declaration nests, through the
        types it references (``-1`` for none to follow)."""
        key = (kind, id_)
        found = self._memo.get(key)
        if found is not None:
            return found
        el = self._pool.get(key)
        if el is None:
            # A dangling reference compares equal only to the same dangling
            # reference: there is no structure to compare it by.
            found = self._memo[key] = (self._intern(("missing", kind, id_)), 0, -1)
            return found
        # `_depth` bounds the recursion before a height is known; the height
        # makes the answer the same whichever node reached the type first.
        # `_nesting` and `below` do the same for element nesting.
        if self._depth >= _MAX_TYPE_DEPTH:
            raise _too_deep(kind, id_)
        # A placeholder first, so a type that reaches itself terminates.
        self._memo[key] = (self._intern(("cycle", kind, id_)), 0, -1)
        self._depth += 1
        token, height, below = self._node(el)
        self._depth -= 1
        if height + 1 > _MAX_TYPE_DEPTH:
            raise _too_deep(kind, id_)
        found = self._memo[key] = (token, height + 1, below)
        return found

    def _node(self, el) -> tuple[int, int, int]:
        """``(token, height, below)`` for one element of a type declaration,
        ``below`` how many elements deep it nests: 0 for none, and a
        referenced type's declaration one level below the element naming it.
        """
        if self._nesting > _MAX_ELEMENT_DEPTH:
            raise _too_nested(strip_ns(el.tag))
        self._nesting += 1
        tag = strip_ns(el.tag)
        defaults = _TYPE_DEFAULTS.get(tag, _EMPTY)
        attrs: list = []
        height = below = 0
        for name, value in sorted(el.attrib.items()):
            if (name.startswith("{") or name in _NOT_STRUCTURE
                    or defaults.get(name) == value):
                continue
            if name == "type":
                kind = _TYPE_REFERENCES.get((tag, el.get("bType")))
                if kind is not None:
                    token, deeper, under = self._resolve(kind, value)
                    attrs.append((name, token))
                    height = max(height, deeper)
                    below = max(below, under + 1)
                    continue
            attrs.append((name, value))
        if tag in ("DA", "BDA"):
            address = self._short_address(el)
            if address is not None:
                attrs.append(("sAddr", address))
        own_ns = _namespace(el.tag)
        children = []
        for child in el:
            if (strip_ns(child.tag) in ("", "Private", "Text")
                    or _namespace(child.tag) != own_ns):
                continue
            token, deeper, under = self._node(child)
            children.append(token)
            height = max(height, deeper)
            below = max(below, under + 1)
        self._nesting -= 1
        if below > _MAX_ELEMENT_DEPTH:
            raise _too_nested(tag)
        form = (tag, tuple(attrs), _text(el).strip(), tuple(children))
        return self._intern(form), height, below


def _too_deep(kind, id_) -> SclError:
    return SclError(f"{kind} {id_!r} nests types more than {_MAX_TYPE_DEPTH} "
                    f"deep; a comparison refuses rather than follow it")


def _too_nested(where) -> SclError:
    return SclError(f"{where} nests elements more than {_MAX_ELEMENT_DEPTH} "
                    f"deep; a comparison refuses rather than follow it")


def _text(el) -> str:
    """An element's own text: what precedes its first child, and what follows
    each comment in it.

    The parser keeps comments, so text a comment interrupts --
    ``<Val><!-- note -->10</Val>`` -- is that comment's ``tail``, not the
    element's ``text``. The comment's own text is not the element's, and
    neither is a child element's, which is why this is not ``itertext()``.
    """
    if len(el) == 0:
        return el.text or ""
    return (el.text or "") + "".join(child.tail or "" for child in el
                                     if child.tag is ET.Comment)


def _namespace(tag) -> str:
    return tag[1:].partition("}")[0] if tag.startswith("{") else ""


# What names an element rather than describing it: never reported as a change,
# because it is what the two sides were paired on.
_LN_IDENTITY = frozenset({"lnClass", "inst", "prefix"})
_NAME_IDENTITY = frozenset({"name", "ix"})
# `sAddr` is read through the caller's `short_address` and reported in its own
# bucket, never as an attribute change.
_INSTANCE_SKIP = _NAME_IDENTITY | {"sAddr"}


def _s_addr(el):
    """The default short-address reader: the standard ``sAddr`` attribute."""
    return el.get("sAddr")


def _vals(dai) -> dict:
    """``{field name: text}`` for a `DAI`'s `Val` children.

    ``Val`` for the one value, ``Val[sGroup=N]`` for a value per setting group.
    """
    out: dict = {}
    if dai is None:
        return out
    for val in children_local(dai, "Val"):
        group = val.get("sGroup")
        out.setdefault(f"Val[sGroup={group}]" if group else "Val", _text(val))
    return out


def _logical_nodes(ied) -> dict:
    """``{ref: LogicalNode}``, the ref carrying no IED name.

    ``LDInst/LNName`` for a node in a logical device -- the device's ``inst``
    rather than its MMS domain, because the domain embeds the IED name and the
    two sides must line up when the names differ. A node declared straight
    under an access point has no logical device, and gets ``[APName]/LNName``.
    """
    out: dict = {}
    for ld in ied.ldevices():
        for ln in ld.logical_nodes:
            out.setdefault(f"{ld.inst}/{ln.name}", ln)
    for ap in ied.access_points:
        for ln in ap.logical_nodes:
            out.setdefault(f"[{ap.name}]/{ln.name}", ln)
    return out


# The attributes that decide what a source resolves to in the publishers
# document: the memo key for one resolution.
_SOURCE_ATTRIBUTES = ("iedName", "ldInst", "prefix", "lnClass", "lnInst",
                      "doName", "srcLDInst", "srcPrefix", "srcLNClass",
                      "srcLNInst", "srcCBName")


def _data_ref(ext):
    """``LDInst/LNName.DO.DA`` -- the data an input takes, or ``None``."""
    if not ext.do_name:
        return None
    ln = _ln_name(ext.prefix, ext.ln_class, ext.ln_inst)
    path = ext.do_name + (f".{ext.da_name}" if ext.da_name else "")
    return f"{ext.ld_inst or ''}/{ln}.{path}"


def _cb_ref(ext):
    """``LDInst/LNName.CBName`` -- the control block, or ``None``.

    61850-6's defaults apply: no ``srcLNClass`` is ``LLN0``, and no
    ``srcLDInst`` is the logical device of the data the input takes.
    """
    if not ext.src_cb_name:
        return None
    ln = _ln_name(ext.src_prefix, ext.src_ln_class or "LLN0", ext.src_ln_inst)
    return f"{ext.src_ld_inst or ext.ld_inst or ''}/{ln}.{ext.src_cb_name}"


def _ext_refs(ied) -> list:
    """``[(LN ref, ExtRef)]`` for every input in the IED, in document order."""
    return [(ln_ref, ext) for ln_ref, ln in _logical_nodes(ied).items()
            for ext in ln.ext_refs]


def _repeated(listed) -> set:
    """The ``intAddr`` values more than one input of ``listed`` carries."""
    seen: set = set()
    out: set = set()
    for _ln_ref, ext in listed:
        if ext.int_addr:
            (out if ext.int_addr in seen else seen).add(ext.int_addr)
    return out


def _connected_aps(ied) -> dict:
    """``{apName: (subnetwork name, ConnectedAP)}`` for one IED, first wins."""
    out: dict = {}
    for subnetwork in ied.document.communication.subnetworks:
        for ap in subnetwork.connected_aps:
            if ap.ied_name == ied.name:
                out.setdefault(ap.ap_name, (subnetwork.name, ap))
    return out


def _ap_values(entry) -> dict:
    if entry is None:
        return {}
    subnetwork, ap = entry
    return {"SubNetwork": subnetwork, **ap.address.params}


def _control_block_addresses(aps) -> dict:
    """``{(GSE|SMV, ldInst, cbName): ControlBlockAddress}`` across the IED's
    access points: an address that moved to another access point is still
    the same control block's address."""
    out: dict = {}
    for _subnetwork, ap in aps.values():
        for block in list(ap.gses) + list(ap.smvs):
            out.setdefault((block.kind, block.ld_inst, block.cb_name), block)
    return out


def _block_values(block) -> dict:
    if block is None:
        return {}
    values = dict(block.address.params)
    if block.min_time is not None:
        values["MinTime"] = block.min_time
    if block.max_time is not None:
        values["MaxTime"] = block.max_time
    return values


# Children a control block may carry more than one of, compared as a set of
# entries rather than flattened attribute by attribute: the subscribers a
# GOOSE names (`IEDName`) and the clients a report is enabled for (`ClientLN`).
_LIST_ELEMENTS = frozenset({"IEDName", "ClientLN"})


def _flatten(el, skip=frozenset(), prefix="", table=_EMPTY, defaults=None,
             level=0) -> dict:
    """``{field name: value}`` for an element and the standard elements in it.

    A child's attributes are named through it -- ``TrgOps.dchg``,
    ``RptEnabled.max`` -- and its text by its own name. A list element
    becomes one field holding every entry, sorted: ``IEDName`` ->
    ``"IED2, IED3"``, each entry less the attributes at their default in
    ``table``. `Private`, `Text` and foreign-namespace content are left out,
    as they are everywhere in this module.

    ``defaults``, when given, receives ``{field name: default}`` for every
    attribute ``table`` gives a default and an element present leaves out.

    ``level`` is how deep ``el`` is below the block; past
    :data:`_MAX_ELEMENT_DEPTH` this raises :class:`~py61850.errors.SclError`.
    """
    out: dict = {}
    if el is None:
        return out
    if level > _MAX_ELEMENT_DEPTH:
        raise _too_nested(strip_ns(el.tag))
    for name, value in el.attrib.items():
        if not name.startswith("{") and name not in skip:
            out[prefix + name] = value
    if defaults is not None:
        for name, value in table.get(strip_ns(el.tag), _EMPTY).items():
            if name not in el.attrib and name not in skip:
                defaults[prefix + name] = value
    text = _text(el).strip()
    if prefix and text:
        out[prefix[:-1]] = text
    lists: dict = {}
    own_ns = _namespace(el.tag)
    for child in el:
        tag = strip_ns(child.tag)
        if tag in ("", "Private", "Text") or _namespace(child.tag) != own_ns:
            continue
        if tag in _LIST_ELEMENTS:
            lists.setdefault(prefix + tag, []).append(_describe(child, table))
        else:
            out.update(_flatten(child, prefix=f"{prefix}{tag}.", table=table,
                                defaults=defaults, level=level + 1))
    for name, entries in lists.items():
        out[name] = ", ".join(sorted(entries))
    return out


def _describe(el, table=_EMPTY) -> str:
    """One list entry as text: its own text, then its attributes by name,
    less those at their default in ``table``."""
    defaults = table.get(strip_ns(el.tag), _EMPTY)
    parts = [_text(el).strip()]
    parts += [f"{name}={value}" for name, value in sorted(el.attrib.items())
              if not name.startswith("{") and defaults.get(name) != value]
    return " ".join(part for part in parts if part)


def _member(fcda) -> str:
    """``LDInst/LNName.DO.DA [FC]`` -- one dataset member, IED name free."""
    path = fcda.do_name + (f".{fcda.da_name}" if fcda.da_name else "")
    ix = fcda.element.get("ix")
    return (f"{fcda.ld_inst}/{fcda.ln_name}.{path}"
            f"{f'({ix})' if ix else ''} [{fcda.fc}]")


def _desc(node) -> dict:
    return {"desc": node.desc} if node is not None and node.desc is not None else {}


def _named(el, tags) -> dict:
    """``{(tag, name): child}`` for the direct children of ``el`` in ``tags``.

    The name carries the array index when there is one -- ``ix`` -- written
    ``name(ix)`` as a reference spells an array element.
    """
    out: dict = {}
    if el is None:
        return out
    for tag in tags:
        for child in children_local(el, tag):
            name = child.get("name") or ""
            ix = child.get("ix")
            out.setdefault((tag, f"{name}({ix})" if ix else name), child)
    return out


def _element(node):
    return None if node is None else node.element


def _verdict(a, b) -> str:
    if a is None:
        return "only_b"
    if b is None:
        return "only_a"
    return "different"


def _attributes(el, skip=frozenset()) -> dict:
    """``{name: value}`` for an element's standard attributes, less ``skip``.

    ``None`` has none. An attribute in a foreign namespace -- ``{uri}name`` --
    is a vendor's and never compared here.
    """
    if el is None:
        return {}
    return {name: value for name, value in el.attrib.items()
            if name not in skip and not name.startswith("{")}


def _ied(doc, name, label):
    ied = doc.ied(name)
    if ied is None:
        raise SclError(f"IED {name!r} is not in document {label}")
    return ied


def _summary(doc, ied) -> SideSummary:
    header = doc.header
    last = None
    header_el = next(children_local(doc.root, "Header"), None)
    if header_el is not None:
        for history in children_local(header_el, "History"):
            for item in children_local(history, "Hitem"):
                last = item
    return SideSummary(
        ied_name=ied.name, ied_type=ied.type, manufacturer=ied.manufacturer,
        config_version=ied.config_version,
        header_id=header.id if header else None,
        header_version=header.version if header else None,
        header_revision=header.revision if header else None,
        tool_id=header.tool_id if header else None,
        scl_version=doc.root.get("version"), scl_revision=doc.root.get("revision"),
        scl_release=doc.root.get("release"),
        last_when=last.get("when") if last is not None else None,
        last_who=last.get("who") if last is not None else None,
    )
