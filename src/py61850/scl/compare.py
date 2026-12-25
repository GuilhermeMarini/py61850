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
subscriptions   every `ExtRef`, paired by ``intAddr``; and the supervision
                nodes, `LGOS` and `LSVS`, with everything in them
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
with both already parsed, one comparison takes about 50 ms.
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
#   ship: `tExtRef` in 2007B declares none of the four attributes below and in
#   2007B4 declares all four. Across every other element this module compares
#   -- `IED` aside, whose attributes are summarised rather than compared --
#   2007B4 adds no attribute at all, which is why the table is this short.
#
# A value that differs while both sides carry it is a difference whatever the
# editions; only an ABSENCE can be excused, and only by the older side.
_EDITION_ONLY = {
    ("ExtRef", "pServT"): (2007, "B", 4),
    ("ExtRef", "pLN"): (2007, "B", 4),
    ("ExtRef", "pDO"): (2007, "B", 4),
    ("ExtRef", "pDA"): (2007, "B", 4),
}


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

    ``ref`` is the source data, ``LDInst/LNName.DO.DA``, or ``None`` for an
    input bound to a whole control block. ``cb`` is the control block,
    ``LDInst/LNName.CBName``. ``service`` and ``desc`` are what the
    *publishers* document says about that control block and that data when it
    can say -- see :func:`compare_ied` -- and otherwise what the input itself
    says: its ``serviceType``, else its ``pServT``, which restricts the
    service the input may be bound by; its own ``desc``.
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
    when either side is not.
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
    there; no row's ``ref`` carries the name, so the two still line up, and a
    value naming its own IED -- by name or by ``@`` -- is read against its
    own side's name.

    ``short_address(element) -> str | None`` reads the short address of a
    `DAI`, an `SDI`, or a template `DA`/`BDA`. It defaults to the ``sAddr``
    attribute; a vendor library passes its own when the vendor writes the
    address somewhere else in some files.

    ``publishers`` is the document an ExtRef's source is resolved in, for
    BOTH sides: which kind of control block it names, so which service, and
    the source data's description when the input carries none. It defaults
    to ``a``, because a device's CID never contains its publishers.

    Raises :class:`~py61850.errors.SclError` when either IED is not in its
    document.
    """
    if ied_b is None:
        ied_b = ied_a
    side_a = _ied(a, ied_a, "a")
    side_b = _ied(b, ied_b, "b")
    reader = short_address or _s_addr
    run = _Run(side_a, side_b, reader,
               _Structure(a, reader), _Structure(b, reader),
               publishers if publishers is not None else a)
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


class _Run:
    """The state of one comparison: both IEDs, and the rows found so far."""

    def __init__(self, ied_a, ied_b, short_address, types_a, types_b,
                 publishers):
        self.ied_a = ied_a
        self.ied_b = ied_b
        # What `_as_shorthand` needs of each side, computed once: the IED's
        # name and the `inst` of every logical device it has.
        self._self_a = (ied_a.name, frozenset(ld.inst for ld in ied_a.ldevices()))
        self._self_b = (ied_b.name, frozenset(ld.inst for ld in ied_b.ldevices()))
        self.short_address = short_address
        self.types_a = types_a
        self.types_b = types_b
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

    # -- communication -------------------------------------------------------

    def communication(self):
        """The IED's access points on each side, and its GSE/SMV addresses.

        Each side is looked up under its OWN IED name, so a comparison of two
        differently named IEDs compares their addresses rather than reporting
        both access points missing.
        """
        aps_a = _connected_aps(self.ied_a)
        aps_b = _connected_aps(self.ied_b)
        for name in sorted(aps_a.keys() | aps_b.keys()):
            ap_a, ap_b = aps_a.get(name), aps_b.get(name)
            fields = _changes(_ap_values(ap_a), _ap_values(ap_b))
            if ap_a is None or ap_b is None or fields:
                self.add("communication", "ConnectedAP", name,
                         _verdict(ap_a, ap_b), fields)
        blocks_a = _control_block_addresses(aps_a)
        blocks_b = _control_block_addresses(aps_b)
        for key in sorted(blocks_a.keys() | blocks_b.keys()):
            kind, ld_inst, cb_name = key
            block_a, block_b = blocks_a.get(key), blocks_b.get(key)
            fields = _changes(_block_values(block_a), _block_values(block_b))
            if block_a is None or block_b is None or fields:
                self.add("communication", kind, f"{ld_inst}/LLN0.{cb_name}",
                         _verdict(block_a, block_b), fields)

    # -- subscriptions -------------------------------------------------------

    def subscriptions(self):
        """Every input of the IED, paired by ``intAddr``.

        An engineering tool writes every input a device offers, mapped or
        not, so "mapped only on the device" is a source on one side over a
        placeholder on the other -- not an input present on one side.
        """
        refs_a = _keyed_ext_refs(self.ied_a)
        refs_b = _keyed_ext_refs(self.ied_b)
        for key in sorted(refs_a.keys() | refs_b.keys()):
            ext_a, ext_b = refs_a.get(key), refs_b.get(key)
            source_a = self._source(ext_a)
            source_b = self._source(ext_b)
            fields = self._excuse_edition(
                key, "ExtRef", _attribute_changes(_element(ext_a),
                                                  _element(ext_b), {"intAddr"}))
            changed = None
            if ext_a is None or ext_b is None:
                verdict = _verdict(ext_a, ext_b)
            elif source_a is None and source_b is None:
                if not fields:
                    continue
                verdict = "different"
            elif source_a is None or source_b is None:
                verdict = _verdict(source_a, source_b)
            else:
                changed = tuple(part for part in _SOURCE_PARTS
                                if getattr(source_a, part) != getattr(source_b, part))
                if not changed and not fields:
                    continue
                verdict = "different"
            self.add("subscriptions", "ExtRef", key, verdict, fields,
                     ExtRefDetail(source_a, source_b, changed,
                                  ext_a is not None, ext_b is not None))

    def _excuse_edition(self, ref, tag, fields) -> list[FieldChange]:
        """``fields`` less the absences the older side's edition explains,
        each of which is counted as ``edition`` noise instead."""
        out = []
        for field in fields:
            first = _EDITION_ONLY.get((tag, field.name))
            if first is not None and (field.a is None) != (field.b is None):
                missing = self.ied_a if field.a is None else self.ied_b
                if _edition_key(missing.document) < first:
                    self.noise("edition", ref, field.name, field.a, field.b)
                    continue
            out.append(field)
        return out

    def _source(self, ext):
        """``ext``'s source, or ``None`` for a placeholder or no input."""
        if ext is None or not ext.ied_name:
            return None
        key = tuple(ext.element.get(name) for name in _SOURCE_ATTRIBUTES)
        if key not in self._published:
            self._published[key] = self._resolve(ext)
        service, desc = self._published[key]
        return ExtRefSource(
            ied=ext.ied_name, ref=_data_ref(ext), cb=_cb_ref(ext),
            service=next((v for v in (service, ext.service_type,
                                       ext.element.get("pServT"))
                          if v is not None), None),
            desc=ext.desc if ext.desc is not None else desc)

    def _resolve(self, ext):
        """``(service, desc)`` for a source, from the *publishers* document."""
        service = desc = None
        block = source_control_block(self.publishers, ext.element)
        if block is not None:
            service = SERVICE_TYPE.get(strip_ns(block.tag))
        publisher = self.publishers.ied(ext.ied_name)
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
        lns_a, lns_b = _logical_nodes(self.ied_a), _logical_nodes(self.ied_b)
        for ref in sorted(lns_a.keys() | lns_b.keys()):
            ln_a, ln_b = lns_a.get(ref), lns_b.get(ref)
            classes = {ln.ln_class for ln in (ln_a, ln_b) if ln is not None}
            category = ("subscriptions"
                        if classes.intersection(SUPERVISION_LN_CLASSES)
                        else "model")
            if ln_a is None or ln_b is None:
                self.add(category, "LN", ref, _verdict(ln_a, ln_b),
                         _attribute_changes(_element(ln_a), _element(ln_b),
                                            _LN_IDENTITY))
                continue
            changes = _attribute_changes(ln_a.element, ln_b.element,
                                         _LN_IDENTITY | {"lnType"})
            if changes:
                self.add(category, "LN", ref, "different", changes)
            self._ln_type(ref, ln_a.ln_type, ln_b.ln_type)
            self._controls(ref, ln_a, ln_b)
            values = ("subscriptions" if category == "subscriptions"
                      else "values")
            self._data_objects(ref, ln_a.element, ln_b.element, category, values)

    def _controls(self, ln_ref, ln_a, ln_b):
        """Control blocks, datasets and the `SettingControl` of one node."""
        blocks_a = {(cb.kind, name): cb for name, cb in ln_a.control_blocks.items()}
        blocks_b = {(cb.kind, name): cb for name, cb in ln_b.control_blocks.items()}
        for key in sorted(blocks_a.keys() | blocks_b.keys()):
            kind, name = key
            block_a, block_b = blocks_a.get(key), blocks_b.get(key)
            fields = _changes(_flatten(_element(block_a), _NAME_IDENTITY),
                              _flatten(_element(block_b), _NAME_IDENTITY))
            if block_a is None or block_b is None or fields:
                self.add("control", kind, f"{ln_ref}.{name}",
                         _verdict(block_a, block_b), fields)
        sets_a, sets_b = ln_a.data_sets, ln_b.data_sets
        for name in sorted(sets_a.keys() | sets_b.keys()):
            set_a, set_b = sets_a.get(name), sets_b.get(name)
            members_a = [_member(f) for f in set_a.fcdas] if set_a else []
            members_b = [_member(f) for f in set_b.fcdas] if set_b else []
            fields = _changes(_desc(set_a), _desc(set_b))
            if set_a is not None and set_b is not None and (
                    members_a == members_b and not fields):
                continue
            shared_a = [m for m in members_a if m in members_b]
            shared_b = [m for m in members_b if m in members_a]
            detail = DataSetDetail(
                only_a=tuple(m for m in members_a if m not in members_b),
                only_b=tuple(m for m in members_b if m not in members_a),
                count_a=len(members_a), count_b=len(members_b),
                reordered=shared_a != shared_b)
            self.add("control", "DataSet", f"{ln_ref}.{name}",
                     _verdict(set_a, set_b), fields, detail)
        setting_a = next(children_local(ln_a.element, "SettingControl"), None)
        setting_b = next(children_local(ln_b.element, "SettingControl"), None)
        fields = _changes(_flatten(setting_a), _flatten(setting_b))
        if fields or (setting_a is None) != (setting_b is None):
            self.add("control", "SettingControl", f"{ln_ref}.SettingControl",
                     _verdict(setting_a, setting_b), fields)

    def _ln_type(self, ref, id_a, id_b):
        """Two nodes' types, compared by what they declare and not by ``id``.

        An exporter is free to rename every type on the way out, and one does
        -- in both directions, and swapping two ids outright. Equal structure
        under another id is ``type_renamed`` noise; any structural difference
        is a ``model`` row, whatever the ids say.
        """
        if self.types_a.of("LNodeType", id_a) == self.types_b.of("LNodeType", id_b):
            if id_a != id_b:
                self.noise("type_renamed", ref, "lnType", id_a, id_b)
            return
        dos_a = self.types_a.data_objects(id_a)
        dos_b = self.types_b.data_objects(id_b)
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

    def _data_objects(self, ln_ref, el_a, el_b, category, values):
        dois_a, dois_b = _named(el_a, ("DOI",)), _named(el_b, ("DOI",))
        for key in sorted(dois_a.keys() | dois_b.keys()):
            doi_a, doi_b = dois_a.get(key), dois_b.get(key)
            ref = f"{ln_ref}.{key[1]}"
            if doi_a is None or doi_b is None:
                self.add(category, "DOI", ref, _verdict(doi_a, doi_b),
                         _attribute_changes(doi_a, doi_b, _NAME_IDENTITY))
                continue
            changes = _attribute_changes(doi_a, doi_b, _NAME_IDENTITY)
            if changes:
                self.add(category, "DOI", ref, "different", changes)
            self._attributes(ref, doi_a, doi_b, values)

    def _attributes(self, parent_ref, el_a, el_b, category):
        """The `SDI`/`DAI` instances under two matching parents, recursively."""
        kids_a = _named(el_a, ("SDI", "DAI"))
        kids_b = _named(el_b, ("SDI", "DAI"))
        for key in sorted(kids_a.keys() | kids_b.keys()):
            tag, name = key
            ref = f"{parent_ref}.{name}"
            kid_a, kid_b = kids_a.get(key), kids_b.get(key)
            changes = _attribute_changes(kid_a, kid_b, _INSTANCE_SKIP)
            if kid_a is None or kid_b is None:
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
            if tag == "DAI":
                changes += self._value_changes(ref, kid_a, kid_b)
            address_a = self.short_address(kid_a)
            address_b = self.short_address(kid_b)
            if address_a != address_b:
                self.short_addresses.append(
                    ShortAddressDifference(ref, address_a, address_b))
            if changes:
                self.add(category, tag, ref, "different", changes)
            if tag == "SDI":
                self._attributes(ref, kid_a, kid_b, category)

    def _value_changes(self, ref, dai_a, dai_b) -> list[FieldChange]:
        """The `Val` differences of one `DAI`, one field per setting group.

        A value that differs only because one side writes Edition 2.1's ``@``
        for its own IED name, and the other the name itself, is the same
        value: it is counted as ``at_shorthand`` noise, never a change.
        """
        vals_a, vals_b = _vals(dai_a), _vals(dai_b)
        out = []
        for name in sorted(vals_a.keys() | vals_b.keys()):
            va, vb = vals_a.get(name), vals_b.get(name)
            if va == vb:
                continue
            if (va is not None and vb is not None
                    and _as_shorthand(va, *self._self_a)
                    == _as_shorthand(vb, *self._self_b)):
                # Both name their own IED. With `@` on one side that is the
                # shorthand; with neither, it is two IEDs of different names
                # each naming itself, which is what the caller asked to
                # compare and no more a difference than the refs are.
                if "@" in (va[:1], vb[:1]):
                    self.noise("at_shorthand", ref, name, va, vb)
                continue
            out.append(FieldChange(name, va, vb))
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


class _Structure:
    """The structure of one document's types, as comparable values.

    A type's canonical form is its element with every ``id`` replaced by the
    canonical form of what it names, all the way down. Two types are the same
    when their forms are equal, whatever either was called. Built on demand
    and memoised per document, so a type shared by forty nodes is resolved
    once.

    **Left out**, because none of it changes what a type declares: ``id``,
    ``desc``, ``LNodeType@iedType``, `Text`, `Private`, comments, and any
    attribute or element in a foreign namespace. **Kept**, because each of
    them does: every other standard attribute (``fc``, ``bType``, ``count``,
    the trigger options, ``valKind``...), the `Val` defaults a type declares,
    `ProtNs`, and the ORDER of children -- a `BDA` sequence is the order an
    MMS structure is encoded in.

    A `DA`'s or `BDA`'s ``sAddr`` is read through the caller's
    ``short_address``, as an instance's is, so a vendor that writes its short
    address in its own attribute in one file and in ``sAddr`` in the other is
    not reported as having changed every type that carries one. Unlike an
    instance's, a template short address that differs is a structural
    difference: the type does not say which instance it will be read for.
    """

    def __init__(self, doc, short_address):
        self._pool = _pool(doc.root)
        self._short_address = short_address
        self._memo: dict = {}

    def of(self, kind, id_):
        key = (kind, id_)
        found = self._memo.get(key)
        if found is not None:
            return found
        el = self._pool.get(key)
        if el is None:
            # A dangling reference compares equal only to the same dangling
            # reference: there is no structure to compare it by.
            self._memo[key] = ("missing", kind, id_)
            return self._memo[key]
        # A placeholder first, so a type that reaches itself terminates.
        self._memo[key] = ("cycle", kind, id_)
        self._memo[key] = self._node(el)
        return self._memo[key]

    def data_objects(self, id_) -> dict:
        """``{DO name: canonical form}`` for an `LNodeType`, in declared order."""
        el = self._pool.get(("LNodeType", id_))
        if el is None:
            return {}
        return {do.get("name") or "": self._node(do)
                for do in children_local(el, "DO")}

    def _node(self, el):
        tag = strip_ns(el.tag)
        attrs = []
        for name, value in sorted(el.attrib.items()):
            if name.startswith("{") or name in _NOT_STRUCTURE:
                continue
            if name == "type":
                kind = _TYPE_REFERENCES.get((tag, el.get("bType")))
                if kind is not None:
                    attrs.append((name, self.of(kind, value)))
                    continue
            attrs.append((name, value))
        if tag in ("DA", "BDA"):
            address = self._short_address(el)
            if address is not None:
                attrs.append(("sAddr", address))
        own_ns = _namespace(el.tag)
        children = tuple(
            self._node(child) for child in el
            if strip_ns(child.tag) not in ("", "Private", "Text")
            and _namespace(child.tag) == own_ns)
        return (tag, tuple(attrs), (el.text or "").strip(), children)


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
        out.setdefault(f"Val[sGroup={group}]" if group else "Val", val.text or "")
    return out


def _as_shorthand(value: str, name: str, ld_insts: frozenset) -> str:
    """``value`` with a leading self-reference written Edition 2.1's way, ``@``.

    61850-6 Ed2.1 lets ``@`` stand for the IED's own name at the start of an
    object reference: ``@CFG/LLN0.DS1`` in IED ``R1`` is ``R1CFG/LLN0.DS1``.
    The name alone is not enough to recognise the long form, because one IED's
    name may begin another's -- ``R1X`` is not ``R1`` with a device ``X...``.
    So it is only taken for a self-reference when what follows the name, up
    to the ``/`` or the end, is the ``inst`` of one of this IED's own logical
    devices. The end counts because a reference may name a logical device and
    nothing in it: ``GrRef.setSrcRef`` holds ``@CFG``.
    """
    if value.startswith("@"):
        return value
    if name and value.startswith(name):
        rest = value[len(name):]
        if rest.partition("/")[0] in ld_insts:
            return "@" + rest
    return value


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


def _keyed_ext_refs(ied) -> dict:
    """``{key: ExtRef}`` for every input in the IED, in document order.

    The key is the ``intAddr``. An input with none -- legal, and 304 of one
    reference station's 15,835 -- is keyed by its node and its source
    instead, because that is all that identifies it. An address that repeats
    is paired in document order, the second occurrence keyed ``"VB001 #2"``.
    """
    out: dict = {}
    seen: dict = {}
    for ln_ref, ln in _logical_nodes(ied).items():
        for ext in ln.ext_refs:
            base = ext.int_addr or (
                f"{ln_ref} <- {ext.ied_name or ''}:{_data_ref(ext) or _cb_ref(ext)}")
            seen[base] = seen.get(base, 0) + 1
            out[base if seen[base] == 1 else f"{base} #{seen[base]}"] = ext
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


def _flatten(el, skip=frozenset(), prefix="") -> dict:
    """``{field name: value}`` for an element and the standard elements in it.

    A child's attributes are named through it -- ``TrgOps.dchg``,
    ``RptEnabled.max`` -- and its text by its own name. A list element
    becomes one field holding every entry, sorted: ``IEDName`` ->
    ``"IED2, IED3"``. `Private`, `Text` and foreign-namespace content are left
    out, as they are everywhere in this module.
    """
    out: dict = {}
    if el is None:
        return out
    for name, value in el.attrib.items():
        if not name.startswith("{") and name not in skip:
            out[prefix + name] = value
    text = (el.text or "").strip()
    if prefix and text:
        out[prefix[:-1]] = text
    lists: dict = {}
    own_ns = _namespace(el.tag)
    for child in el:
        tag = strip_ns(child.tag)
        if tag in ("", "Private", "Text") or _namespace(child.tag) != own_ns:
            continue
        if tag in _LIST_ELEMENTS:
            lists.setdefault(prefix + tag, []).append(_describe(child))
        else:
            out.update(_flatten(child, prefix=f"{prefix}{tag}."))
    for name, entries in lists.items():
        out[name] = ", ".join(sorted(entries))
    return out


def _describe(el) -> str:
    """One list entry as text: its own text, then its attributes by name."""
    parts = [(el.text or "").strip()]
    parts += [f"{name}={value}" for name, value in sorted(el.attrib.items())
              if not name.startswith("{")]
    return " ".join(part for part in parts if part)


def _member(fcda) -> str:
    """``LDInst/LNName.DO.DA [FC]`` -- one dataset member, IED name free."""
    path = fcda.do_name + (f".{fcda.da_name}" if fcda.da_name else "")
    ix = fcda.element.get("ix")
    return (f"{fcda.ld_inst}/{fcda.ln_name}.{path}"
            f"{f'({ix})' if ix else ''} [{fcda.fc}]")


def _desc(node) -> dict:
    return {"desc": node.desc} if node is not None and node.desc is not None else {}


def _changes(values_a, values_b) -> list[FieldChange]:
    """``FieldChange`` for every name whose value differs, by name."""
    return [FieldChange(name, values_a.get(name), values_b.get(name))
            for name in sorted(values_a.keys() | values_b.keys())
            if values_a.get(name) != values_b.get(name)]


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


def _attribute_changes(el_a, el_b, skip=frozenset()) -> list[FieldChange]:
    """The standard attributes that differ between two elements, by name.

    Either element may be ``None``, and then every attribute of the other is a
    change. An attribute in a foreign namespace -- ``{uri}name`` -- is a
    vendor's and never compared here.
    """
    attrs_a = el_a.attrib if el_a is not None else _EMPTY
    attrs_b = el_b.attrib if el_b is not None else _EMPTY
    out = []
    for name in sorted(attrs_a.keys() | attrs_b.keys()):
        if name in skip or name.startswith("{"):
            continue
        va, vb = attrs_a.get(name), attrs_b.get(name)
        if va != vb:
            out.append(FieldChange(name, va, vb))
    return out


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
