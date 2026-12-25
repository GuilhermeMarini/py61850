# Changelog — py61850

What changed in each released version. `ROADMAP.md` is the other half and is
forward-looking: it says what the library can do and what is planned, this says
what moved and when.

**This file starts at 0.5.0.** Releases up to 0.4.0 were written up in their
GitHub release bodies and are still there; they are not reconstructed here,
because a record invented after the fact is worth less than a link to the one
that was written at the time.

---

## 0.7.0 — unreleased

**`py61850.scl` can compare one IED in two SCL documents.** `compare_ied` was
built to compare a relay's running CID with that IED in the project SCD, and it
is vendor-neutral: nothing in it knows whose relay it is.

```python
from py61850.scl import SclDocument, compare_ied

scd = SclDocument.parse("station.scd")          # the reference
cid = SclDocument.parse("running.cid")          # what the device serves
result = compare_ied(scd, cid, ied_a="QPC1_TR1_UPC1")

for row in result.category("subscriptions"):
    print(row.kind, row.ref, row.verdict, row.fields, row.detail)
print(result.noise, result.short_addresses)
```

The point is that most of what a plain diff of those two files reports is not a
change. On one measured pair, 86 of 103 value differences were one reference
spelled two ways, and 11 of 13 type differences were one type under two `id`s.
So the result has three parts: **differences**, which are real; **noise**, which
is counted with examples and never shown as a change; and **short addresses**,
which are reported without interpretation.

### Differences

Every row is in one of five categories, in this order:

- **communication**: the IED's `ConnectedAP` (subnetwork and `Address`), and
  each `GSE`/`SMV`;
- **control**: `GSEControl`, `SampledValueControl`, `ReportControl`,
  `LogControl` and `SettingControl`, flattened to fields such as
  `TrgOps.dchg`, plus each `DataSet` with the members found on one side only;
- **subscriptions**: every `ExtRef`, and everything in the `LGOS`/`LSVS`
  supervision nodes;
- **model**: `LN`/`LN0`/`DOI` on one side only or with a changed `desc`, and
  `LNodeType`s whose structure differs;
- **values**: `DAI` values outside supervision, and `DAI`/`SDI` on one side
  only.

A row carries `category`, `kind`, `ref`, `verdict` (`different`, `only_a`,
`only_b`) and `fields` as `(name, a, b)`. Three kinds also carry a `detail`:
`ExtRefDetail`, `DataSetDetail` or `LnTypeDetail`. Rows are sorted by category,
then by `ref`.

**`ref` never contains the IED name.** It reads `CFG/LLN0.GoCB1` or
`CON/CSWI1.Pos.Oper.ctlVal`, and for an `ExtRef` it is the `intAddr`. That keeps
the two sides aligned when their IED names differ, which is the case when a
relay runs another IED's CID and is compared with the IED the project assigns
to it.

**Inputs are paired by `intAddr`.** An engineering tool writes every input a
device offers, including unmapped ones, so "mapped only on the relay" shows up
as a source on one side against a placeholder on the other. It does not show up
as an input present on one side only. Each mapped side gets an `ExtRefSource`
(`ied`, `ref`, `cb`, `service`, `desc`), and `changed` lists the parts that
differ. `service` is looked up in a *publishers* document for both sides,
because a CID never contains its publishers. That document defaults to the
reference. When the lookup fails, the input's own `serviceType` is used, then
its `pServT`. `desc` is the input's own unless it is empty, and otherwise the
publisher's description of the source data. An input bound to its own IED is
resolved in its own side's document, where the name cannot belong to another
IED.

**An input belongs to a logical node.** The node is the `LN` field of its row,
reported when the input moved. Where an `intAddr` repeats, on either side,
inputs are paired by address and node, with a `ref` such as `VB001 in
CFG/GGIO1`. Only inputs that still collide, inside one node, are paired in
document order.

**Datasets are compared in order.** A GOOSE frame carries its dataset in member
order and the subscriber decodes by position, so the same members in a
different order count as a difference (`reordered`).

### Noise

- **`at_shorthand`**: Edition 2.1 lets `@` stand for the IED's own name in a
  value. One side writes `@CFG` and the other the name followed by `CFG`. This
  also applies to a reference to a logical device alone, which is what
  `GrRef.setSrcRef` holds. If `@` expands to a different value, that is a
  difference.
- **`type_renamed`**: the same `LNodeType` under a different `id`. Types are
  compared by structure all the way down, so the rule covers ids renamed in
  either direction and ids swapped between two types. A renamed type whose
  structure differs is a `model` row, and so is one `id` that means two
  different types.
  `same_data_type` is unchanged; it compares `id` deliberately and is still the
  right test for an import.
- **`edition`**: an attribute missing from a file whose edition does not define
  it, so that file could not have written it. That includes the input's
  service when only `pServT` gives it. The rule applies between two elements
  both sides have. An input or block on one side only is reported whole.

**The edition rule is measured, not generated.** Neither generated table can say
which attributes exist in which edition. `_content_models` holds element names
from 2007B4 only, and `_nsd_types` holds data-object classes. The rule is
therefore a short hand-written table backed by two pieces of evidence. First,
an exporter that writes a CID in 2007B with no release drops `pServT` on every
input (19 on one relay). Second, IEC's 2007B and 2007B4 schema packages, which
this repository does not ship, were checked by hand, element by element. That
includes the elements declared inside another type, such as `SmvOpts`. Two
elements the comparison reads gain attributes: `tExtRef` gains exactly
`pServT`, `pLN`, `pDO` and `pDA`, and `SmvOpts` gains `synchSourceId`. Nothing
else changes. 2007B4 is the newest edition in the table. A 2007C5 file, which
adds `uuid` attributes throughout, still shows those as changes against an
older one. Only an absence on the older side is excused. A value that differs
while both sides carry it is always reported.

### What the schema makes equal

Some differences are not changes because the schema defines both spellings as
the same value. These are neither rows nor noise, and a row's `fields` still
show what each file wrote:

- **An attribute left out, against the same attribute written at its default.**
  The defaults are taken from the XSD: each side's own edition's for the
  elements compared field by field, and the same table in every edition for
  type declarations. Edition 2 (2007B and 2007B4, which agree) covers:
  - `desc=""` on `LN`, `LN0`, `DOI`, `SDI`, `DAI`, `DataSet`, `ExtRef`, the
    four control blocks, `SettingControl`, `RptEnabled` and `ClientLN`;
  - `GSEControl` `type`, `fixedOffs`, `securityEnable`;
  - `SampledValueControl` `multicast`, `smpMod`, `securityEnable`;
  - `ReportControl` `intgPd`, `buffered`, `bufTime`, `indexed`;
  - `LogControl` `intgPd`, `prefix`, `lnClass`, `logEna`, `reasonCode`,
    `bufTime`;
  - `SettingControl` `actSG`, and `RptEnabled` `max`;
  - every `TrgOps`, `OptFields` and `SmvOpts` attribute;
  - `ClientLN` `prefix`.

  Edition 1 (1.7) declares a subset. Two of its defaults differ:
  `DAI@valKind` defaults to `Set`, and `SmvOpts@sampleSynchronized` to `false`
  (fixed `true` in Edition 2). For types: `DO@transient`, `SDO@count`,
  `DA`/`BDA` `valKind`, `count` and `valImport`, `DA` `dchg`/`qchg`/`dupd`, and
  `ProtNs@type`. Edition 2 gives a `DAI`'s `valKind` and `valImport` no default
  while giving its `DA`'s one, so a `DAI` that leaves them out is read as what
  its type declares.
- **An empty `prefix`, `lnInst`, `srcPrefix` or `srcLNInst` on an `ExtRef`**,
  against none. `extref`'s own matching already reads them that way. This
  holds across editions too: 1.7 gives `ExtRef@prefix` the default `""` and
  Edition 2 gives it none, and neither default is consulted for these four.
- **A hexadecimal `MAC-ADDRESS`, `APPID` or `VLAN-ID` in a different letter
  case.**

### Under two IED names

When the two IED names differ, every spelling of an IED's own name is read
against that side's name, and `@` is read the same way. That covers `DAI`
values, an `ExtRef`'s `iedName` (and the key of an input with no `intAddr`),
and a control block's `appID`, `smvID` and `rptID`. Two IEDs that each name
themselves therefore line up. The same text naming one side's own IED and the
other side's foreign one is reported as a change. An identifier is matched on
the leading name alone, because on one project SCD all 51 `appID`s and
`smvID`s are the IED name followed by `_` and a suffix, never by a logical
device.

### Short addresses

A changed `sAddr` goes into `short_addresses` and nowhere else, as
`(ref, a, b)`. Its grammar belongs to the vendor that wrote the file, so
deciding whether `db:GBFO1` → `db:GBFO2` is a renumbering or a remapped input is
left to a vendor library. The caller passes `short_address(element)` to define
what a short address is. The default reads `sAddr`. A vendor that writes the
address in its own attribute in some files supplies a reader for that. The same
reader is applied to template `DA`/`BDA`, so moving the address to another
attribute does not make every type look changed.

### Not compared

`Private` elements and foreign-namespace content (vendor material, apart from
what the short-address reader reads), `Text`, comments, `Services`, and the
`IED` element's own attributes. The parser keeps comments, so text a comment
interrupts is that comment's tail: `<Val><!-- note -->10</Val>` is read as
`10` wherever the comparison reads an element's own text -- a `Val`, a type
declaration, a control block's children. The last of these are summarised per side in
`SideSummary`, along with the `Header`, the edition from the `SCL` root, and
the last `History` item's `when`/`who`. A `Header` version is shown but is not
treated as a change: on 32 relays of one station every version differed from
the project's, including relays with no real differences.

### Measured

These were run locally on one real pair, a 30 MB SCD and one relay's 0.8 MB CID
(both 2007B4), which are not part of the repository.

- With parsing excluded, the comparison takes about 50 ms. Parsing the SCD
  takes 0.7 s.
- The result is 23 rows and 3 `at_shorthand` noise, with no short-address
  differences.
- The deepest type nesting is 5, from an `LNodeType` to an `EnumType`. This
  holds for all 400 of the SCD's `LNodeType`s and for the CID's.
- Each of the SCD's 32 IEDs compared with itself gives zero rows, zero noise
  and zero short addresses. That includes a gateway whose logical nodes sit
  directly under an access point and whose inputs have no `intAddr`.

### Crafted input

The type declarations come from the files being compared. Each distinct
structure is interned once, as a token shared by both documents. Comparing two
types is then a single integer comparison, and the work is linear in the number
of types. Take a type that holds two members of the next type, 16 levels deep.
Comparing it makes 33 short-address comparisons, against 196,606 when the two
expanded trees are compared. A type nested more than **32** types deep raises
`SclError` instead of exhausting the stack.

Element nesting comes from the files too. Past **128** elements -- `SDI`s
below a `DOI`, a control block's children, or a type's elements below its
`LNodeType` counted through every type they reference -- a comparison raises
`SclError` as well. Measured on the same pair, a whole document is 11 elements
deep, a `DOI` holds 4 levels, a control block 3, and an `LNodeType` reaches 9
through its types; a chain of types at the 32 cap reaches 63. Parsing itself is
not bounded by this.

### Surface

`py61850.scl.__all__` goes from **132 to 146** names. Nothing was removed and no
existing name changed meaning. The new names are `compare_ied`,
`IedComparison`, `SideSummary`, `Difference`, `FieldChange`, `ExtRefSource`,
`ExtRefDetail`, `DataSetDetail`, `LnTypeDetail`, `ShortAddressDifference`,
`Noise`, `NoiseExample`, `COMPARE_CATEGORIES` and `NOISE_KINDS`. They are all
frozen dataclasses or constants.

---

## 0.6.0 — 2026-09-29

**File downloads can retry and resume.** It is opt-in in the library and on by
default in `mms-files`. Who drives it is the caller's choice:
`get_file` / `download_file` take `retry=RetryPolicy(...)` and do it themselves,
or every error they raise carries `.transfer`, a `TransferState` the caller
passes back as `resume_from=` whenever it chooses. The command line has
`--retries N` (default 2), `--retry-delay S` and `--continue`.

How a resume is checked is not the caller's choice. MMS resumes natively, since
FileOpen carries an `initialPosition`, but it has no checksum service. So a
resume must report the same `sizeOfFile` as the first open (or, when the server
reports no size, the same `lastModified`),
and its reopen starts one chunk (at least 512 bytes) early so those bytes can be
compared with the tail already held. The overlap is also what catches a server
that ignores `initialPosition` and sends from byte 0; after one of those, the
client stops seeking against that server. A failed check restarts from byte 0.
It is never an error.

Classification is structural. `MmsError` now carries `error_class` /
`error_code` (`"file"`, `"file-busy"`), and `is_retryable` reads those rather
than the message. Transport failures and file-busy are retryable; a missing
file, access denied or a reject are final.

**The length check applies to resumed transfers only.** When a transfer
continued earlier bytes, its total has to equal the reported `sizeOfFile`, or
the result is discarded and the file is read again from byte 0. A transfer read
in one pass ends where the server says it does. Live IEDs report the size too
loosely for it to be more than that. Schneider MiCOM (P139, P632) and GE UR
(L90) report 0 for every file and then send tens of kilobytes. SEL relays
overstate the files they generate: `CFG.TXT` on a 487E is reported as 2632 bytes
and sent as 2267, identically on every read, ending on a clean line. A reported
size of 0 is treated as unknown.

One behaviour change comes with it, and it is deliberate:

- **`download_file` writes through `<path>.part`** and renames the file into
  place when complete, so `<path>` never holds a partial file. A failed download
  leaves the `.part` and a `.part.json` sidecar for `resume=True` to continue.

Measured on live IEDs, all read-only. The **GE 850D** reports size and
lastModified and honours `initialPosition`, and a resume from byte 2048 reopened
at 1536 and verified. The **Schneider P139 / P632** and **GE L90** report size 0,
send no lastModified and ignore `initialPosition`. With no identity to check,
they restart from byte 0, which is the correct result there. Every **SEL**
tested (451, 487E, 421, 311C, 751) associated but answered FileDirectory with
`file-access-denied` until file services were enabled in their settings. Once
enabled, all five refuse `initialPosition` with `position-invalid`, so on SEL a
retry restarts from byte 0, which is correct but not faster.

**The size decides a resumed file's identity whenever it is known.** Siemens
SIPROTEC 5 reports the relay's own clock as `lastModified` on every FileOpen:
two opens of an untouched file four seconds apart gave `191844Z` and `191848Z`,
while the directory kept the real date. Requiring `lastModified` to match would
have refused every resume on a server that seeks correctly. On a 7SJ85 a resume
from byte 5000 reopened at 4488 and produced an identical file, both in memory
and from a `.part`.

**SEL lastModified times are repaired.** The SEL-451 and SEL-311C pad each
GeneralizedTime field with a space instead of a zero (`2026 928183420Z`), which
`mms-files --list` printed garbled. `DirEntry.last_modified`, and the identity a
resume checks, now read `20260928183420Z`. Spaces are replaced only when the
result is a valid GeneralizedTime; anything else is passed through unchanged.

`pdu.decode_file_open` (private) now returns `lastModified` as a third element.
`FileTransfer.file_open` still returns `(frsm_id, size)`.

**`ruff` and `mypy` are now part of the gate.** Nothing a caller can observe
changes: no name added or removed, no signature moved, no behaviour different.
It is recorded because the standard a library is held to is part of what the
library is — and because the last section below is a defect that was caught
rather than shipped.

`ruff` runs over the whole repository with `E, F, W, I, UP, B` at
`target-version = "py313"`; `mypy` runs over `src/py61850/scl` with the flags
`pac-ct` uses. Both are **development** dependencies, pinned in the workflow and
deliberately absent from the package metadata: `importlib.metadata.requires()`
reports extras with their markers, so a `dev` extra would show up in the list CI
asserts is empty. `pip install py61850` still pulls nothing.

**263 findings closed, the large majority mechanically.** `ruff check --fix`
closed 239 of them (the running total rises to 275, because fixing one finding
exposes another), and 36 were closed by hand. `UP` was affordable only because
0.5.0 raised the floor: 189 of the 214 findings in `src/` are auto-fixable at
3.13, against 16 at the old `>=3.9`. `from __future__ import annotations` is
gone from the 20 modules that carried it, and the `typing.List` / `Optional` /
`Tuple` imports with them.

**26 `mypy` findings, and not one of them was a bug.** That is worth saying
plainly, because the case for a type checker is usually a case about defects and
this is not one. **Fourteen of the 26 are a guard silently encoding an invariant
about another function's return type** — `can_add_report_control` returning
`False` implies a `ConfReportControl` exists, which was true, load-bearing and
written nowhere. The annotations that close them are the point of the exercise.
Eight sites carry `# type: ignore` with the reason on the line above; two of
those are the `try`/`except ImportError` fallback for the optional generated
table, a shape `mypy` cannot express at all.

**Two changes that are not merely cosmetic, both behaviour-preserving:**

- `zip()` now states `strict=` at every call. Three say `strict=True`, where a
  guard on the line above already forces equal lengths and the parameter simply
  writes that guard down. Seven say `strict=False`, where unequal lengths are
  the point — `zip(ranks, ranks[1:])` is the pairwise idiom, and `strict=True`
  would raise on every call.
- `SclDocument.parse` is annotated `-> Self` instead of `-> SclDocument`. It
  ends in `return cls(...)`, so `Self` is the more accurate of the two — and it
  was the one forward reference in the package, which is the next section.

### The future-import deletion was verified for 3.13, not only for 3.14

Deleting `from __future__ import annotations` makes annotations evaluate at
definition time again. **On Python 3.14 it does not**, because PEP 649 makes
them lazy by default — so a tree stripped of those imports can import cleanly,
pass its whole suite on 3.14, and still raise `NameError` at import on the 3.13
floor this package declares.

The check that matters is therefore not that the package imports. Every one of
the **712 annotation scopes** across its 57 modules was evaluated eagerly, and
**one genuine forward reference turned up**: `SclDocument.parse`, whose return
annotation named the class being defined. On 3.13 that is an import-time
`NameError` in the package's central module. It is the `-> Self` change above.

### Verification

1,411 tests, unchanged and all passing, on Python 3.14.6 against the editable
tree. `ruff check .` and `python -m mypy` both clean. `pac-ct`'s 942 tests pass
against this tree, which is the seam nothing in CI checks. `py61850` still has
**zero runtime dependencies**, which CI asserts on every run.

---

## 0.5.0 — 2026-09-15

**`py61850.scl` can now CHANGE an SCL document, not only read one and write it
back.** 0.3.0 gave the object model, 0.4.0 gave the byte-faithful round trip,
and this release puts an edit layer between them: four invertible primitives, a
schema-ordering table that decides where a new element goes, and the IEC 61850-6
rules that make an edit valid rather than merely applied.

The surface grows from **31 names to 132**. Nothing was removed and nothing
changed meaning — see *Compatibility* at the end, where that is measured rather
than asserted.

### The shape of it

Every function returns **a list of edits the caller applies in one go**, and
`apply_edit` returns the edit that undoes it. That is the whole design: an
operation that touches six elements in four sections of the file is one call,
one application and one undo step.

```python
from py61850.scl import SclDocument, Connection, subscribe

doc = SclDocument.parse("station.scd")

sink  = doc.ied("QMA1_MU1").ext_refs()[2]            # an input awaiting a source
block = doc.ied("TR01_2414").control_blocks()[3]     # the GOOSE that publishes it
fcda  = block.logical_node.data_sets[block.dat_set].fcdas[12]

edits = subscribe(doc, [Connection(sink=sink.element,
                                   fcda=fcda.element,
                                   control_block=block.element)])

undo = doc.apply_edit(edits)     # ONE history entry, however many edits it is
doc.write("station.scd")         # byte-faithful everywhere it did not touch
doc.apply_edit(undo)             # and exactly reversible
```

**The edit layer works on `xml.etree` elements, not on the model objects.** The
model is how you find things; `.element` is what you hand to an edit function.
That is deliberate — an edit has to be expressible for a part of the file the
read model does not cover, and the `Substation` section below is exactly that
case.

Depending on what the document already holds, that one `subscribe` call writes
the ExtRef's binding attributes, creates the `Inputs` element if the logical
node has none, and — **when asked for, with `ignore_supervision=False`, which is
not the default** — instantiates the `LGOS`/`LSVS` supervision logical node that
watches the subscribed control block, allocating its `inst` against what the IED
already uses. Whether that is one edit or six, it is one call, one application
and one undo, and undoing it serialises byte-identically to what was there
before. A property test generates edit sequences and asserts exactly that.

It also refuses: the pair above was chosen by the type-restriction guard, and
the first candidate tried was rejected with

```
EditRejected: ExtRef expects SPS.t (Timestamp); SPS.stVal is BOOLEAN
```

**A rejected edit changes nothing.** Every guard raises `EditRejected` before
touching the tree; there is no partially applied state to clean up.

### What was added

101 names, in fourteen modules. By area:

| Area | New names | What it covers |
|---|---:|---|
| `edit` | 5 | `Insert`, `Remove`, `SetAttributes`, `SetTextContent`, `EditRejected` — the primitives, each computing its inverse before it applies |
| `ordering` | 3 | `reference_for`, `may_contain`, `content_model` — schema-ordered insertion, table-driven from the SCL content models |
| `extref` | 12 | `subscribe` / `unsubscribe` / `is_subscribed`, the type-restriction matching behind them, and `fcda_type` |
| `control_block` | 9 | `control_blocks`, `update_dat_set`, `remove_control_block`, `updated_conf_rev`, `path_id`, `control_block_obj_ref` |
| `data_set` | 10 | `can_add_data_set`, create / update / remove, `can_add_fcda`, `remove_fcda`, `max_attributes` |
| `address` | 6 | `create_gse`, `create_smv`, `change_gse_content`, `change_smv_content`, `change_gse_or_smv_address` |
| `report_control` | 7 | `can_add_report_control`, create / update, `max_report_control`, `number_report_control_instances` |
| `sampled_value_control` | 3 | `can_add_sampled_value_control`, create, update |
| `ied` | 5 | `insert_ied`, `remove_ied`, `update_ied` — and the rename fan-out, which is the substance |
| `supervision` | 11 | `can_instantiate_supervision`, `instantiate_supervision`, `remove_supervision`, `max_supervision` |
| `data_types` | 8 | `import_lnode_types`, `update_lnode_type`, `remove_data_type`, `same_data_type`, `lnode_type_conflicts` |
| `substation` | 10 | `update_substation`, `update_voltage_level`, `update_bay`, `remove_process_element`, `prune_lnode_specification` |
| `generator` | 11 | `next_mac_address`, `next_app_id`, `next_ln_inst`, `unique_element_name` and the ranges they allocate from |
| `controls` | 1 | `CONTROL_BLOCK_TAGS` |

Three of those are worth naming individually, because they are the ones that do
more than their name suggests:

- **`update_ied` renames across the whole document, not just the `IED`.**
  Renaming an IED has to follow every `ExtRef@iedName`, every concatenated
  object reference that embeds it, and the control-block and supervision
  references that name it — six element names in all, which is what the schema
  requires rather than what a search-and-replace would find. `remove_ied`
  cleans up the subscriptions and supervisions pointing at what it removes.
- **`import_lnode_types` merges type templates between documents**, with a
  three-way conflict policy, because 165 type ids are shared between a pair of
  the three reference exports and **141 of them carry different content**. Reuse
  is decided on the type's whole closure, not on the element that names it.
- **`remove_control_block` sweeps by the block**, taking the `GSE` or `SMV`
  address with it and the supervisions that watch it.

### Where this differs from OpenSCD

`open-scd-core` and `scl-lib` are this layer's reference, and the comparison is
behavioural: what theirs does against what ours does. Most divergences are
Python idiom or the fact that this document is an `xml.etree` tree on a server
rather than a DOM in a browser. These are the ones a caller actually meets.

- **Every function returns everything you should apply, input edit first.** The
  reference is not uniform here — one function returns the array including the
  edit you passed it, another returns only the extra edit, a third returns a
  plural array again — so a caller has to remember, per function, whether to
  also apply its own input. Ours has one rule. The cost is a return type that
  disagrees with the reference's for some functions, and the benefit is that
  applying a fragment on its own and leaving the document half-corrected is not
  a mistake you can make.
- **Refusals where the reference guesses.** Subscribing refuses a connection it
  cannot supervise; importing a type refuses an id collision rather than picking
  a winner; inserting an IED refuses a name the target already holds. Each of
  those is a place the reference proceeds. The reasoning is the same every
  time: this library produces files that go back into DIGSI and SEL Architect,
  and a wrong answer that loads is worse than a refusal that does not.
- **Three named outcomes replace a boolean** where an import can reuse, rename
  or conflict, because two of the three are success and a boolean cannot say
  which.
- **`fcda_type` keeps its name**, where the reference calls the same function
  `fcdaBaseTypes`. It was already in 0.4.0's public surface and this is a MINOR
  release; renaming a published name is not available, and the existing name is
  the better one anyway — it returns the same `TypeRestriction` that
  `ext_ref_type_restrictions` returns, so the two read as the pair they are.
- **Allocated names are `new<Tag>_01`**, matching the reference's documented
  behaviour. Ours briefly produced `DataSet`/`DataSet_1` and that was corrected
  before this tag.
- **`prune_lnode_specification` is not called `updateLnType`**, because the
  reference's name for it disagrees with its own doc comment, its return type
  and its directory: it updates no `lnType`, it removes an `LNode`'s
  specification children, and those children live in IEC TR 61850-6-100's
  namespace inside a `Private` rather than in 61850-6 at all.
- **`unique_element_name` is public**, where the reference does not export it.

### What this release does not implement

Stated because overstating it is the one thing a release note can get wrong that
nobody notices for a year.

- **Nothing renames a `GSEControl`.** The reference exports `createGSEControl`
  and `updateGSEControl`; there is no Python equivalent. `ReportControl` and
  `SampledValueControl` have their full create/update pair, `GSEControl` does
  not. This is a gap the work found in itself and did not close.
- **No IEC namespace (NSD) data ships**, so neither `nsdToJson` nor anything
  built on it has an equivalent. This is a licensing posture, not an oversight.
  It was measured rather than assumed: `pDO` resolves from the document for
  **0 of 1,244** ExtRefs in one reference export, so the data genuinely is not
  in the file.
- **No plugin adapters.** `lNodeTypeToSelection` shapes a type for an
  `oscd-tree-grid` widget; the structure it walks is already reachable through
  `TemplatePool`.
- **No `checkPermission`.** Authorisation belongs to whatever is driving the
  library.
- **`Substation` and `Log` still have no READ MODEL**, and the distinction from
  the edit layer above is real. `update_substation`, `update_voltage_level`,
  `update_bay` and `remove_process_element` work on the tree directly and are
  tested against fixtures built by hand. There is no `doc.substation()` object
  tree, because **all twenty-three Substation-section element names appear zero
  times in all three reference exports**, in every namespace — a test asserts
  that emptiness by scanning the bytes. Building a read model with nothing to
  check it against is how a reader acquires confident wrong answers.

### Python 3.13 is the new floor

`requires-python` moves from `>=3.9` to `>=3.13`. **Two reasons, and they are
not the same kind of reason:**

- **3.9 and 3.10 are dead weight.** 3.9 reached end of life in October 2025 and
  3.10 does so in October 2026. That half is a date.
- **3.11 and 3.12 are dropped for breadth, not for age.** Both are still
  supported upstream. Six interpreters is more compatibility surface than a
  library whose consumers all move together has any reason to carry, and one
  fewer axis on the matrix is one fewer place a difference can hide. That half
  is a judgement, and it is recorded as one.

**This cannot break code that already runs.** A floor is enforced by the
resolver, not by the interpreter: `pip install py61850` on 3.12 is served 0.4.0
and never a failure. That is why it travels in a MINOR release alongside a
strictly additive API, and the distinction is the one that matters — removing a
name breaks a program, raising a floor declines to hand one a newer library.

Nothing in the source branched on the interpreter (`sys.version_info` appears
nowhere in `src/py61850`), so the bump deletes no logic. The CI matrix narrows
from six versions to two; Windows still covers both ends of the supported range,
which is now 3.13 and 3.14.

### Compatibility

**Strictly additive, measured one name at a time.** All 31 names of 0.4.0 were
compared against this tree at the level of kind, module, MRO and the signature of
every public member. The entire difference is four additions: `ExtRef` and
`FCDA` each gained an `element` attribute, and `SclDocument` gained `apply_edit`
and `parent_of`. No name was removed, no signature changed, no class lost a
member and nothing moved module.

One consequence worth stating for anyone holding model objects across an edit:
**`apply_edit` invalidates the lazy caches by ancestry, and a model object you
already hold is not updated.** Editing inside one IED forgets that IED and leaves
the other 57 of a station warm; re-reading the edited one costs about 41 ms
against 3 ms warm on a 22 MB export.

### Verification

1,411 tests, the round trip held against 44 MB of real station exports from
three vendors, and the edit-invertibility property test run over generated
sequences. `py61850` still has **zero runtime dependencies**, which CI asserts
on every run.
