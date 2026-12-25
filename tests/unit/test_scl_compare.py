# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Guilherme Marini
#
# This file is part of py61850. It is free software under the GNU Affero
# General Public License v3 or later; see LICENSE. A commercial licence,
# for use in software you do not wish to release under the AGPL, is
# available from the copyright holder -- see COMMERCIAL.md.
"""`compare_ied`: one IED in two SCL documents.

Every document here is HAND-WRITTEN, one small pair per behaviour, and every
IED and station name in them is invented. The behaviours come from a real
comparison -- a relay's running CID against the project SCD -- but none of
that material is in this repository: what is here is the shape of each quirk,
rebuilt from nothing so the assertion beside it can be read whole.
"""

import tempfile
import unittest

from py61850.errors import SclError
from py61850.scl import SclDocument, compare_ied
from tests.unit import scl_fixtures as fx

#: The type pool most pairs share. Small on purpose: an `LLN0` with a mode, a
#: `GGIO` with two indications, and the two DOTypes and one enumeration those
#: need.
TEMPLATES = fx.templates(
    fx.lnode_type("T_LLN0", "LLN0", dos=[("Mod", "T_INC")]),
    fx.lnode_type("T_GGIO", "GGIO", dos=[("Ind1", "T_SPS"), ("Ind2", "T_SPS")]),
    fx.do_type("T_INC", "INC", das=[
        {"name": "stVal", "fc": "ST", "bType": "INT32"},
        {"name": "ctlModel", "fc": "CF", "bType": "Enum", "type": "E_ctl"}]),
    fx.do_type("T_SPS", "SPS", das=[
        {"name": "stVal", "fc": "ST", "bType": "BOOLEAN"},
        {"name": "dU", "fc": "DC", "bType": "Unicode255"}]),
    fx.enum_type("E_ctl", [(0, "status-only"), (1, "direct-with-normal-security")]),
)


def station(ln0="", lns="", *, name="IED1", templates=TEMPLATES, comm="",
            header=None, version="2007", revision="B", release="4", extra="",
            lds=None):
    """One station holding IED ``name``: an `LDevice` ``CFG`` with an `LN0`
    whose body is ``ln0`` and the logical nodes in ``lns``.

    ``lds`` replaces the whole `Server` body when a test needs more than one
    logical device. ``extra`` is more `IED` elements, after this one.
    """
    body = lds if lds is not None else fx.ldevice("CFG", body=fx.ln0(body=ln0) + lns)
    ied = fx.ied(name, body=fx.access_point(body=body), type="R1",
                 manufacturer="ACME", configVersion="1")
    return fx.scl(header if header is not None else fx.header(), comm, ied, extra,
                  templates, version=version, revision=revision, release=release)


def ggio(body="", inst="1", ln_type="T_GGIO", prefix=""):
    return fx.ln("GGIO", inst=inst, prefix=prefix, ln_type=ln_type, body=body)


class _Pair(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._n = 0

    def doc(self, text):
        self._n += 1
        return SclDocument.parse(fx.write(self._tmp.name, f"d{self._n}.scd", text))

    def compare(self, a_text, b_text, **kwargs):
        kwargs.setdefault("ied_a", "IED1")
        return compare_ied(self.doc(a_text), self.doc(b_text), **kwargs)

    def rows(self, result):
        """``(category, kind, ref, verdict)`` per difference, in result order."""
        return [(d.category, d.kind, d.ref, d.verdict) for d in result.differences]

    def one(self, result, kind, ref):
        found = [d for d in result.differences if d.kind == kind and d.ref == ref]
        self.assertEqual(len(found), 1, self.rows(result))
        return found[0]

    def fields(self, difference):
        return {(f.name, f.a, f.b) for f in difference.fields}

    def noise(self, result, kind):
        return next((n for n in result.noise if n.kind == kind), None)


class TestEntryPoint(_Pair):
    def test_one_ied_against_itself_has_no_difference(self):
        text = station(ln0=fx.doi("Mod", fx.dai("ctlModel", val="status-only")),
                       lns=ggio(fx.doi("Ind1", fx.dai("dU", val="Trip"))))
        result = self.compare(text, text)
        self.assertEqual(result.differences, ())
        self.assertEqual(result.short_addresses, ())
        self.assertEqual(result.noise, ())

    def test_an_ied_missing_from_either_document_is_refused(self):
        text = station()
        with self.assertRaises(SclError):
            self.compare(text, text, ied_a="NOPE")
        with self.assertRaises(SclError):
            self.compare(text, text, ied_b="NOPE")


class TestSideSummary(_Pair):
    HEADER_A = ('<Header id="PRJ" version="301" revision="1.0" toolID="ToolA 3.2">'
                '</Header>')
    HEADER_B = ('<Header id="PRJ" version="347" revision="2.0" toolID="ToolA 3.3">'
                '<History>'
                '<Hitem version="346" revision="1" when="2026-10-01" who="eng1" what="x"/>'
                '<Hitem version="347" revision="2" when="2026-12-15T10:00:00" who="eng2" what="y"/>'
                '</History></Header>')

    def test_each_side_reports_its_header_and_edition(self):
        result = self.compare(station(header=self.HEADER_A),
                              station(header=self.HEADER_B, release=None))
        a, b = result.a, result.b
        self.assertEqual((a.ied_name, a.ied_type, a.header_id, a.header_version,
                          a.header_revision, a.tool_id),
                         ("IED1", "R1", "PRJ", "301", "1.0", "ToolA 3.2"))
        self.assertEqual((a.scl_version, a.scl_revision, a.scl_release, a.edition),
                         ("2007", "B", "4", "2007B4"))
        self.assertEqual((b.header_version, b.tool_id, b.edition),
                         ("347", "ToolA 3.3", "2007B"))

    def test_the_last_history_item_says_when_and_who(self):
        result = self.compare(station(header=self.HEADER_A),
                              station(header=self.HEADER_B))
        self.assertEqual((result.a.last_when, result.a.last_who), (None, None))
        self.assertEqual((result.b.last_when, result.b.last_who),
                         ("2026-12-15T10:00:00", "eng2"))


class TestModel(_Pair):
    def test_a_logical_node_on_one_side_only(self):
        result = self.compare(
            station(lns=ggio() + ggio(inst="2").replace("<LN ", '<LN desc="spare" ')),
            station(lns=ggio()))
        self.assertEqual(self.rows(result),
                         [("model", "LN", "CFG/GGIO2", "only_a")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("lnType", "T_GGIO", None), ("desc", "spare", None)})

    def test_a_whole_logical_device_on_one_side_is_one_row_per_node(self):
        both = fx.ldevice("CFG", body=fx.ln0())
        extra = fx.ldevice("MET", body=fx.ln0() + ggio())
        result = self.compare(station(lds=both), station(lds=both + extra))
        self.assertEqual(self.rows(result),
                         [("model", "LN", "MET/GGIO1", "only_b"),
                          ("model", "LN", "MET/LLN0", "only_b")])

    def test_a_data_object_instance_on_one_side_only(self):
        result = self.compare(
            station(lns=ggio(fx.doi("Ind1", fx.dai("dU", val="A")))),
            station(lns=ggio(fx.doi("Ind1", fx.dai("dU", val="A"))
                             + fx.doi("Ind2", fx.dai("dU", val="B")).replace(
                                 "<DOI ", '<DOI desc="Close" '))))
        self.assertEqual(self.rows(result),
                         [("model", "DOI", "CFG/GGIO1.Ind2", "only_b")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("desc", None, "Close")})

    def test_a_node_outside_any_logical_device_is_named_by_its_access_point(self):
        # 61850-6 lets a gateway declare an interface node straight under an
        # access point. It has no logical device, so no `LDInst/` to name.
        def side(lns):
            return fx.scl(fx.header(), fx.ied("IED1", body=fx.access_point(
                body=fx.ldevice("CFG", body=fx.ln0()), lns=lns)), TEMPLATES)
        result = self.compare(side(fx.ln("ITCI", inst="1")), side(""))
        self.assertEqual(self.rows(result),
                         [("model", "LN", "[S1]/ITCI1", "only_a")])

    def test_an_array_element_is_named_by_its_index(self):
        def side(val):
            return station(lns=ggio(fx.doi("Ind1", '<DAI name="dU" ix="2">'
                                    f'<Val>{val}</Val></DAI>')))
        result = self.compare(side("x"), side("y"))
        self.assertEqual([d.ref for d in result.differences],
                         ["CFG/GGIO1.Ind1.dU(2)"])

    def test_a_changed_description_on_a_logical_node(self):
        result = self.compare(
            station(lns=ggio().replace("<LN ", '<LN desc="Inputs" ')),
            station(lns=ggio().replace("<LN ", '<LN desc="Entradas" ')))
        self.assertEqual(self.rows(result),
                         [("model", "LN", "CFG/GGIO1", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("desc", "Inputs", "Entradas")})


class TestValues(_Pair):
    def pair(self, doi_a, doi_b):
        return self.compare(station(lns=ggio(doi_a)), station(lns=ggio(doi_b)))

    def test_a_changed_value(self):
        result = self.pair(fx.doi("Ind1", fx.dai("dU", val="Trip")),
                           fx.doi("Ind1", fx.dai("dU", val="Disparo")))
        self.assertEqual(self.rows(result),
                         [("values", "DAI", "CFG/GGIO1.Ind1.dU", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("Val", "Trip", "Disparo")})

    def test_a_value_inside_a_structure_names_its_whole_path(self):
        result = self.pair(
            fx.doi("Ind1", fx.sdi("origin", fx.dai("orIdent", val="A"))),
            fx.doi("Ind1", fx.sdi("origin", fx.dai("orIdent", val="B"))))
        self.assertEqual(self.rows(result), [
            ("values", "DAI", "CFG/GGIO1.Ind1.origin.orIdent", "different")])

    def test_a_value_per_setting_group(self):
        def dai(g2):
            return ('<DAI name="dU"><Val sGroup="1">x</Val>'
                    f'<Val sGroup="2">{g2}</Val></DAI>')
        result = self.pair(fx.doi("Ind1", dai("y")), fx.doi("Ind1", dai("z")))
        self.assertEqual(self.fields(result.differences[0]),
                         {("Val[sGroup=2]", "y", "z")})

    def test_an_attribute_instance_on_one_side_only(self):
        result = self.pair(fx.doi("Ind1", fx.dai("dU", val="Trip")),
                           fx.doi("Ind1", fx.dai("dU", val="Trip")
                                  + fx.dai("stVal", s_addr="db:X1")))
        self.assertEqual(self.rows(result),
                         [("values", "DAI", "CFG/GGIO1.Ind1.stVal", "only_b")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("sAddr", None, "db:X1")})

    def test_a_structure_instance_on_one_side_only_is_one_row(self):
        result = self.pair(
            fx.doi("Ind1", fx.sdi("origin", fx.dai("orIdent", val="A")
                                  + fx.dai("orCat", val="1"))),
            fx.doi("Ind1"))
        self.assertEqual(self.rows(result),
                         [("values", "SDI", "CFG/GGIO1.Ind1.origin", "only_a")])


VENDOR_NS = "urn:example:vendor"


def vendor_address(el):
    """A caller's short-address reader: `sAddr`, else a vendor attribute."""
    return el.get("sAddr") or el.get(f"{{{VENDOR_NS}}}addr")


class TestShortAddresses(_Pair):
    def pair(self, doi_a, doi_b, **kwargs):
        return self.compare(station(lns=ggio(doi_a)), station(lns=ggio(doi_b)),
                            **kwargs)

    def test_a_changed_short_address_goes_to_its_own_bucket(self):
        result = self.pair(fx.doi("Ind1", fx.dai("stVal", s_addr="db:A")),
                           fx.doi("Ind1", fx.dai("stVal", s_addr="db:B")))
        self.assertEqual(result.differences, ())
        self.assertEqual([(s.ref, s.a, s.b) for s in result.short_addresses],
                         [("CFG/GGIO1.Ind1.stVal", "db:A", "db:B")])

    def test_a_short_address_on_one_side_only(self):
        result = self.pair(fx.doi("Ind1", fx.dai("stVal", s_addr="db:A")),
                           fx.doi("Ind1", fx.dai("stVal")))
        self.assertEqual([(s.ref, s.a, s.b) for s in result.short_addresses],
                         [("CFG/GGIO1.Ind1.stVal", "db:A", None)])

    def test_a_structure_carries_a_short_address_too(self):
        result = self.pair(fx.doi("Ind1", fx.sdi("origin").replace(
                               "<SDI ", '<SDI sAddr="db:O1" ')),
                           fx.doi("Ind1", fx.sdi("origin").replace(
                               "<SDI ", '<SDI sAddr="db:O2" ')))
        self.assertEqual([(s.ref, s.a, s.b) for s in result.short_addresses],
                         [("CFG/GGIO1.Ind1.origin", "db:O1", "db:O2")])

    def test_the_bucket_is_ordered_by_reference(self):
        result = self.pair(
            fx.doi("Ind2", fx.dai("stVal", s_addr="a2"))
            + fx.doi("Ind1", fx.dai("stVal", s_addr="a1")),
            fx.doi("Ind2", fx.dai("stVal", s_addr="b2"))
            + fx.doi("Ind1", fx.dai("stVal", s_addr="b1")))
        self.assertEqual([s.ref for s in result.short_addresses],
                         ["CFG/GGIO1.Ind1.stVal", "CFG/GGIO1.Ind2.stVal"])

    def test_the_callers_reader_decides_what_a_short_address_is(self):
        vendor = (f'<DAI name="stVal" xmlns:v="{VENDOR_NS}" v:addr="db:A"/>')
        a = fx.doi("Ind1", fx.dai("stVal", s_addr="db:A"))
        b = fx.doi("Ind1", vendor)
        self.assertEqual(self.pair(a, b).short_addresses[0].b, None)
        self.assertEqual(self.pair(a, b, short_address=vendor_address)
                         .short_addresses, ())

    def test_a_one_sided_attribute_reports_the_short_address_the_reader_finds(self):
        vendor = (f'<DAI name="stVal" xmlns:v="{VENDOR_NS}" v:addr="db:V"/>')
        result = self.pair(fx.doi("Ind1"), fx.doi("Ind1", vendor),
                           short_address=vendor_address)
        self.assertEqual(self.fields(result.differences[0]),
                         {("sAddr", None, "db:V")})


def ggio_type(id_, dos=("Ind1", "Ind2"), sps="T_SPS"):
    return fx.lnode_type(id_, "GGIO", dos=[(d, sps) for d in dos])


SPS_DAS = [{"name": "stVal", "fc": "ST", "bType": "BOOLEAN"},
           {"name": "dU", "fc": "DC", "bType": "Unicode255"}]
COMMON_TYPES = (
    fx.lnode_type("T_LLN0", "LLN0", dos=[("Mod", "T_INC")]),
    fx.do_type("T_INC", "INC", das=[
        {"name": "stVal", "fc": "ST", "bType": "INT32"},
        {"name": "ctlModel", "fc": "CF", "bType": "Enum", "type": "E_ctl"}]),
    fx.enum_type("E_ctl", [(0, "status-only"), (1, "direct-with-normal-security")]),
)


def pool(*types):
    return fx.templates(*COMMON_TYPES, *types)


class TestTypesByStructure(_Pair):
    """An exporter may rename every type id; the structure is what is compared."""

    def test_a_renamed_type_with_the_same_structure_is_noise(self):
        # The DOType under it is renamed too: structure is compared all the
        # way down, through every id.
        a = station(lns=ggio(), templates=pool(
            ggio_type("T_GGIO"), fx.do_type("T_SPS", "SPS", das=SPS_DAS)))
        b = station(lns=ggio(ln_type="T_GGIO_2"), templates=pool(
            ggio_type("T_GGIO_2", sps="T_SPS_9"),
            fx.do_type("T_SPS_9", "SPS", das=SPS_DAS)))
        result = self.compare(a, b)
        self.assertEqual(result.differences, ())
        noise = self.noise(result, "type_renamed")
        self.assertEqual(noise.count, 1)
        self.assertEqual([(e.ref, e.name, e.a, e.b) for e in noise.examples],
                         [("CFG/GGIO1", "lnType", "T_GGIO", "T_GGIO_2")])

    def test_two_ids_swapped_between_exports_are_noise(self):
        # T_A and T_B trade meanings, and each node follows its structure to
        # the other id. Compared by id this is two changed types.
        two, one = ("Ind1", "Ind2"), ("Ind1",)
        sps = fx.do_type("T_SPS", "SPS", das=SPS_DAS)
        a = station(lns=ggio(inst="1", ln_type="T_A") + ggio(inst="2", ln_type="T_B"),
                    templates=pool(ggio_type("T_A", two), ggio_type("T_B", one), sps))
        b = station(lns=ggio(inst="1", ln_type="T_B") + ggio(inst="2", ln_type="T_A"),
                    templates=pool(ggio_type("T_A", one), ggio_type("T_B", two), sps))
        result = self.compare(a, b)
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "type_renamed").count, 2)

    def test_a_renamed_type_that_really_differs_is_a_model_difference(self):
        a = station(lns=ggio(), templates=pool(
            ggio_type("T_GGIO", ("Ind1", "Ind2")),
            fx.do_type("T_SPS", "SPS", das=SPS_DAS)))
        b = station(lns=ggio(ln_type="T_GGIO_2"), templates=pool(
            fx.lnode_type("T_GGIO_2", "GGIO", dos=[("Ind1", "T_SPS_Q"),
                                                   ("Ind3", "T_SPS")]),
            fx.do_type("T_SPS", "SPS", das=SPS_DAS),
            fx.do_type("T_SPS_Q", "SPS", das=SPS_DAS + [
                {"name": "q", "fc": "ST", "bType": "Quality"}])))
        result = self.compare(a, b)
        self.assertEqual(self.rows(result),
                         [("model", "lnType", "CFG/GGIO1", "different")])
        detail = result.differences[0].detail
        self.assertEqual((detail.id_a, detail.id_b, detail.only_a, detail.only_b,
                          detail.changed),
                         ("T_GGIO", "T_GGIO_2", ("Ind2",), ("Ind3",), ("Ind1",)))
        self.assertIsNone(self.noise(result, "type_renamed"))

    def test_one_id_meaning_two_things_is_a_difference(self):
        a = station(lns=ggio(), templates=pool(
            ggio_type("T_GGIO", ("Ind1", "Ind2")),
            fx.do_type("T_SPS", "SPS", das=SPS_DAS)))
        b = station(lns=ggio(), templates=pool(
            ggio_type("T_GGIO", ("Ind1",)),
            fx.do_type("T_SPS", "SPS", das=SPS_DAS)))
        result = self.compare(a, b)
        self.assertEqual(self.rows(result),
                         [("model", "lnType", "CFG/GGIO1", "different")])
        self.assertEqual(result.differences[0].detail.only_a, ("Ind2",))

    def test_the_same_objects_in_another_order_are_a_difference(self):
        sps = fx.do_type("T_SPS", "SPS", das=SPS_DAS)
        result = self.compare(
            station(lns=ggio(), templates=pool(ggio_type("T_GGIO", ("Ind1", "Ind2")), sps)),
            station(lns=ggio(), templates=pool(ggio_type("T_GGIO", ("Ind2", "Ind1")), sps)))
        detail = self.one(result, "lnType", "CFG/GGIO1").detail
        self.assertEqual((detail.only_a, detail.only_b, detail.changed,
                          detail.reordered), ((), (), (), True))

    def test_descriptions_and_vendor_material_are_not_structure(self):
        sps = fx.do_type("T_SPS", "SPS", das=SPS_DAS)
        dressed = fx.do_type("T_SPS", "SPS", das=SPS_DAS, body=fx.private(
            "VENDOR-X", "anything")).replace(
            '<DOType ', f'<DOType desc="single point" xmlns:v="{VENDOR_NS}" v:x="1" ')
        result = self.compare(
            station(lns=ggio(), templates=pool(ggio_type("T_GGIO"), sps)),
            station(lns=ggio(ln_type="T_GGIO_2"),
                    templates=pool(ggio_type("T_GGIO_2"), dressed)))
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "type_renamed").count, 1)

    def test_a_template_short_address_is_read_by_the_callers_reader(self):
        plain = fx.do_type("T_SPS", "SPS", das=[
            {"name": "stVal", "fc": "ST", "bType": "BOOLEAN", "sAddr": "db:S"}])
        vendor = fx.do_type("T_SPS", "SPS", das=[
            {"name": "stVal", "fc": "ST", "bType": "BOOLEAN",
             f"xmlns:v=\"{VENDOR_NS}\" v:addr": "db:S"}])
        a = station(lns=ggio(), templates=pool(ggio_type("T_GGIO"), plain))
        b = station(lns=ggio(), templates=pool(ggio_type("T_GGIO"), vendor))
        self.assertEqual(len(self.compare(a, b).differences), 1)
        self.assertEqual(self.compare(a, b, short_address=vendor_address)
                         .differences, ())


def comm(*aps):
    return fx.communication(fx.subnetwork("NET1", aps=aps))


def ip(addr):
    return fx.address(IP=addr, IP_SUBNET="255.255.255.0")


class TestCommunication(_Pair):
    # Parameter names are the model's: `Address` matches a `P` type whatever
    # its case, and keys it upper-cased.
    def test_a_changed_ip_address(self):
        result = self.compare(
            station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.10")))),
            station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.11")))))
        self.assertEqual(self.rows(result),
                         [("communication", "ConnectedAP", "S1", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("IP", "192.0.2.10", "192.0.2.11")})

    def test_the_access_point_missing_from_the_subnetwork(self):
        result = self.compare(
            station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.10")))),
            station(comm=comm()))
        self.assertEqual(self.rows(result),
                         [("communication", "ConnectedAP", "S1", "only_a")])

    def test_other_ieds_access_points_are_not_compared(self):
        result = self.compare(
            station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.10")),
                              fx.connected_ap("IED9", body=ip("192.0.2.90"))),
                    extra=fx.ied("IED9")),
            station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.10")))))
        self.assertEqual(result.differences, ())

    def test_a_parameter_type_is_matched_whatever_its_case(self):
        def gse(**mac):
            return comm(fx.connected_ap("IED1", body=fx.gse(
                "CFG", "GoCB1", fx.address(**mac))))
        result = self.compare(station(comm=gse(MAC_Address="01-0C-CD-01-00-01")),
                              station(comm=gse(MAC_ADDRESS="01-0C-CD-01-00-01")))
        self.assertEqual(result.differences, ())

    def test_a_goose_address_and_its_timing(self):
        def gse(mac, max_time):
            return fx.connected_ap("IED1", body=fx.gse(
                "CFG", "GoCB1", fx.address(MAC_Address=mac, APPID="0001"),
                min_time="4", max_time=max_time))
        result = self.compare(station(comm=comm(gse("01-0C-CD-01-00-01", "1000"))),
                              station(comm=comm(gse("01-0C-CD-01-00-02", "2000"))))
        self.assertEqual(self.rows(result),
                         [("communication", "GSE", "CFG/LLN0.GoCB1", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("MAC-ADDRESS", "01-0C-CD-01-00-01", "01-0C-CD-01-00-02"),
                          ("MaxTime", "1000", "2000")})

    def test_a_sampled_value_address_on_one_side_only(self):
        result = self.compare(
            station(comm=comm(fx.connected_ap("IED1"))),
            station(comm=comm(fx.connected_ap("IED1", body=fx.smv(
                "MU", "SV1", fx.address(APPID="4001"))))))
        self.assertEqual(self.rows(result),
                         [("communication", "SMV", "MU/LLN0.SV1", "only_b")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("APPID", None, "4001")})


def members(*names):
    return [fx.fcda("CFG", "GGIO", name, "ST", ln_inst="1", da_name="stVal")
            for name in names]


class TestControl(_Pair):
    def pair(self, ln0_a, ln0_b):
        return self.compare(station(ln0=ln0_a), station(ln0=ln0_b))

    def test_a_changed_control_block_attribute(self):
        result = self.pair(fx.gse_control("GoCB1", "DS1", app_id="G1", conf_rev="1"),
                           fx.gse_control("GoCB1", "DS1", app_id="G1", conf_rev="2"))
        self.assertEqual(self.rows(result),
                         [("control", "GSEControl", "CFG/LLN0.GoCB1", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("confRev", "1", "2")})

    def test_a_report_control_block_on_one_side_only(self):
        result = self.pair("", fx.report_control("URCB1", "DS1", conf_rev="3"))
        self.assertEqual(self.rows(result),
                         [("control", "ReportControl", "CFG/LLN0.URCB1", "only_b")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("datSet", None, "DS1"), ("confRev", None, "3")})

    def test_the_options_inside_a_report_control_block(self):
        def rcb(dchg, max_):
            return fx.report_control("BRCB1", "DS1", buffered="true", body=(
                fx.trg_ops(dchg=dchg, qchg="true") + fx.opt_fields(seqNum="true")
                + fx.rpt_enabled(max_=max_)))
        result = self.pair(rcb("true", "1"), rcb("false", "2"))
        self.assertEqual(self.fields(result.differences[0]),
                         {("TrgOps.dchg", "true", "false"),
                          ("RptEnabled.max", "1", "2")})

    def test_the_subscribers_a_goose_names(self):
        result = self.pair(
            fx.gse_control("GoCB1", "DS1", body=fx.ied_name("IED2")),
            fx.gse_control("GoCB1", "DS1", body=fx.ied_name("IED2") + fx.ied_name("IED3")))
        self.assertEqual(self.fields(result.differences[0]),
                         {("IEDName", "IED2", "IED2, IED3")})

    def test_dataset_members_on_one_side_only(self):
        result = self.pair(fx.dataset("DS1", fcdas=members("Ind1", "Ind2")),
                           fx.dataset("DS1", fcdas=members("Ind1", "Ind3", "Ind4")))
        self.assertEqual(self.rows(result),
                         [("control", "DataSet", "CFG/LLN0.DS1", "different")])
        detail = result.differences[0].detail
        self.assertEqual((detail.only_a, detail.only_b, detail.count_a,
                          detail.count_b, detail.reordered),
                         (("CFG/GGIO1.Ind2.stVal [ST]",),
                          ("CFG/GGIO1.Ind3.stVal [ST]", "CFG/GGIO1.Ind4.stVal [ST]"),
                          2, 3, False))

    def test_the_same_members_in_another_order_are_a_difference(self):
        # A GOOSE frame carries its dataset in member order, and a subscriber
        # decodes by position.
        result = self.pair(fx.dataset("DS1", fcdas=members("Ind1", "Ind2")),
                           fx.dataset("DS1", fcdas=members("Ind2", "Ind1")))
        detail = self.one(result, "DataSet", "CFG/LLN0.DS1").detail
        self.assertEqual((detail.only_a, detail.only_b, detail.reordered),
                         ((), (), True))

    def test_a_dataset_on_one_side_only_lists_its_members(self):
        result = self.pair(fx.dataset("DS1", fcdas=members("Ind1")), "")
        difference = self.one(result, "DataSet", "CFG/LLN0.DS1")
        self.assertEqual((difference.verdict, difference.detail.only_a,
                          difference.detail.count_b),
                         ("only_a", ("CFG/GGIO1.Ind1.stVal [ST]",), 0))

    def test_a_sampled_value_control_block(self):
        result = self.pair(
            fx.smv_control("SV1", "DS1", body=fx.smv_opts(refreshTime="true")),
            fx.smv_control("SV1", "DS1", body=fx.smv_opts(refreshTime="false")))
        self.assertEqual(self.rows(result), [
            ("control", "SampledValueControl", "CFG/LLN0.SV1", "different")])

    def test_the_active_setting_group(self):
        result = self.pair(fx.setting_control(act_sg="1"),
                           fx.setting_control(act_sg="2"))
        self.assertEqual(self.rows(result), [
            ("control", "SettingControl", "CFG/LLN0.SettingControl", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("actSG", "1", "2")})


def placeholder(int_addr, **attrs):
    """An unmapped input, as an engineering tool writes every input it offers."""
    return fx.ext_ref(intAddr=int_addr, **attrs)


def mapped(int_addr, ied="PUB1", do="Ind1", cb="GoCB1", **attrs):
    attrs.setdefault("serviceType", "GOOSE")
    return fx.ext_ref(intAddr=int_addr, iedName=ied, ldInst="CFG", lnClass="GGIO",
                      lnInst="1", doName=do, daName="stVal", srcLDInst="CFG",
                      srcLNClass="LLN0", srcCBName=cb, **attrs)


def publisher(name="PUB1", cb="GSEControl", desc="Breaker closed"):
    """An IED publishing GoCB1 from CFG, with ``Ind1``'s description."""
    block = (fx.gse_control("GoCB1", "DS1") if cb == "GSEControl"
             else fx.smv_control("GoCB1", "DS1"))
    return fx.ied(name, body=fx.access_point(body=fx.ldevice("CFG", body=(
        fx.ln0(body=block)
        + ggio(fx.doi("Ind1").replace("<DOI ", f'<DOI desc="{desc}" '))))))


def subscriber(*refs):
    """IED1 with these inputs, in a station that also holds PUB1."""
    return station(ln0=fx.inputs(*refs), extra=publisher())


class TestSubscriptions(_Pair):
    def source(self, s):
        return None if s is None else (s.ied, s.ref, s.cb, s.service, s.desc)

    def test_mapped_only_on_one_side_is_a_source_over_a_placeholder(self):
        result = self.compare(subscriber(placeholder("VB001")),
                              station(ln0=fx.inputs(mapped("VB001", desc="52a"))))
        self.assertEqual(self.rows(result),
                         [("subscriptions", "ExtRef", "VB001", "only_b")])
        detail = result.differences[0].detail
        self.assertEqual(self.source(detail.a), None)
        self.assertEqual(self.source(detail.b),
                         ("PUB1", "CFG/GGIO1.Ind1.stVal", "CFG/LLN0.GoCB1",
                          "GOOSE", "52a"))
        self.assertEqual((detail.in_a, detail.in_b, detail.changed),
                         (True, True, None))

    def test_inputs_pair_by_internal_address_not_by_position(self):
        result = self.compare(
            subscriber(placeholder("VB001"), mapped("VB002")),
            subscriber(mapped("VB002"), placeholder("VB001")))
        self.assertEqual(result.differences, ())

    def test_a_resourced_input_names_the_parts_that_changed(self):
        # The same `desc` on both, so the description cannot change with them.
        result = self.compare(subscriber(mapped("VB001", desc="52a")),
                              subscriber(mapped("VB001", ied="PUB2", do="Ind2",
                                                cb="GoCB2", desc="52a")))
        difference = self.one(result, "ExtRef", "VB001")
        self.assertEqual(difference.verdict, "different")
        self.assertEqual(difference.detail.changed, ("ied", "cb", "ref"))

    def test_the_same_source_with_only_a_new_description(self):
        result = self.compare(subscriber(mapped("VB001", desc="Old")),
                              subscriber(mapped("VB001", desc="New")))
        difference = self.one(result, "ExtRef", "VB001")
        self.assertEqual(difference.detail.changed, ("desc",))
        self.assertEqual(self.fields(difference), {("desc", "Old", "New")})

    def test_an_input_the_other_side_does_not_offer_at_all(self):
        result = self.compare(subscriber(placeholder("VB001"), placeholder("VB002")),
                              subscriber(placeholder("VB001")))
        difference = self.one(result, "ExtRef", "VB002")
        self.assertEqual((difference.verdict, difference.detail.in_a,
                          difference.detail.in_b), ("only_a", True, False))

    def test_the_publisher_is_resolved_from_the_reference_document(self):
        # The device file never contains its publishers. The input there names
        # no service and no description; the reference document supplies both.
        bare = mapped("VB001")
        bare = bare.replace(' serviceType="GOOSE"', "")
        result = self.compare(subscriber(placeholder("VB001")),
                              station(ln0=fx.inputs(bare)))
        source = result.differences[0].detail.b
        self.assertEqual((source.service, source.desc), ("GOOSE", "Breaker closed"))

    def test_a_third_document_may_resolve_the_publishers(self):
        third = self.doc(station(name="IEDX", extra=publisher(
            cb="SampledValueControl", desc="Current")))
        result = self.compare(subscriber(placeholder("VB001")),
                              station(ln0=fx.inputs(mapped("VB001"))),
                              publishers=third)
        source = result.differences[0].detail.b
        self.assertEqual((source.service, source.desc), ("SMV", "Current"))

    def test_an_unknown_publisher_is_described_by_the_input_alone(self):
        result = self.compare(subscriber(placeholder("VB001")),
                              station(ln0=fx.inputs(mapped(
                                  "VB001", ied="GONE", serviceType="SMV"))))
        source = result.differences[0].detail.b
        self.assertEqual(self.source(source),
                         ("GONE", "CFG/GGIO1.Ind1.stVal", "CFG/LLN0.GoCB1",
                          "SMV", None))

    def test_the_declared_service_type_is_the_last_resort_for_the_service(self):
        # Unknown publisher and no `serviceType`: `pServT` restricts what the
        # input may be bound by, so it still says which service it is.
        ref = mapped("VB001", ied="GONE", pServT="GOOSE").replace(
            ' serviceType="GOOSE"', "")
        result = self.compare(subscriber(placeholder("VB001")), subscriber(ref))
        self.assertEqual(result.differences[0].detail.b.service, "GOOSE")

    def test_an_input_bound_to_a_whole_control_block_names_no_data(self):
        whole = fx.ext_ref(intAddr="VB040", iedName="PUB1", srcLDInst="CFG",
                           srcLNClass="LLN0", srcCBName="GoCB1")
        result = self.compare(subscriber(placeholder("VB040")), subscriber(whole))
        self.assertIsNone(result.differences[0].detail.b.ref)

    def test_inputs_without_an_internal_address_pair_by_their_source(self):
        no_addr = mapped("x").replace(' intAddr="x"', "")
        result = self.compare(subscriber(no_addr), subscriber(no_addr))
        self.assertEqual(result.differences, ())
        result = self.compare(subscriber(no_addr), subscriber())
        self.assertEqual([d.verdict for d in result.differences], ["only_a"])

    def test_an_address_repeated_within_one_node_pairs_in_document_order(self):
        # Across nodes the node tells two such inputs apart (see
        # TestInputsByNode); inside one node nothing does but their order.
        result = self.compare(
            subscriber(mapped("VB001", do="Ind1"), mapped("VB001", do="Ind2")),
            subscriber(mapped("VB001", do="Ind1"), mapped("VB001", do="Ind3")))
        self.assertEqual(self.rows(result), [
            ("subscriptions", "ExtRef", "VB001 in CFG/LLN0 #2", "different")])


class TestEditionOnlyAttributes(_Pair):
    """An attribute the older side's edition does not define is not a change."""

    def pair(self, ref_a, ref_b, release_a="4", release_b=None, version_b="2007",
             revision_b="B"):
        a = station(ln0=fx.inputs(ref_a), release=release_a)
        b = station(ln0=fx.inputs(ref_b), version=version_b, revision=revision_b,
                    release=release_b)
        return self.compare(a, b)

    def test_pservt_missing_from_an_edition_2_file_is_noise(self):
        result = self.pair(placeholder("VB001", pServT="GOOSE"), placeholder("VB001"))
        self.assertEqual(result.differences, ())
        noise = self.noise(result, "edition")
        self.assertEqual(noise.count, 1)
        self.assertEqual([(e.ref, e.name, e.a, e.b) for e in noise.examples],
                         [("VB001", "pServT", "GOOSE", None)])

    def test_pservt_missing_from_a_file_of_the_same_edition_is_a_difference(self):
        result = self.pair(placeholder("VB001", pServT="GOOSE"), placeholder("VB001"),
                           release_b="4")
        self.assertEqual(self.rows(result),
                         [("subscriptions", "ExtRef", "VB001", "different")])
        self.assertEqual(self.fields(result.differences[0]),
                         {("pServT", "GOOSE", None)})
        self.assertIsNone(self.noise(result, "edition"))

    def test_the_newer_file_may_be_either_side(self):
        a = station(ln0=fx.inputs(placeholder("VB001")), release=None)
        b = station(ln0=fx.inputs(placeholder("VB001", pLN="GGIO", pDO="Ind")))
        result = self.compare(a, b)
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "edition").count, 2)

    def test_a_mapped_input_keeps_its_source_and_loses_only_the_noise(self):
        result = self.pair(mapped("VB001", desc="52a", pServT="GOOSE"),
                           mapped("VB001", desc="52a"))
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "edition").count, 1)

    def test_an_attribute_both_editions_define_is_still_a_difference(self):
        result = self.pair(placeholder("VB001", serviceType="GOOSE"),
                           placeholder("VB001"))
        self.assertEqual(self.fields(result.differences[0]),
                         {("serviceType", "GOOSE", None)})

    def test_a_file_with_no_edition_at_all_is_edition_1(self):
        result = self.pair(placeholder("VB001", pServT="GOOSE"), placeholder("VB001"),
                           version_b=None, revision_b=None)
        self.assertEqual(result.differences, ())

    def test_a_value_that_differs_is_a_difference_whatever_the_editions(self):
        result = self.pair(placeholder("VB001", pServT="GOOSE"),
                           placeholder("VB001", pServT="SMV"))
        self.assertEqual(self.fields(result.differences[0]),
                         {("pServT", "GOOSE", "SMV")})

    def test_an_input_on_one_side_only_is_reported_whole(self):
        # The rule excuses an attribute missing from the other side's input;
        # an input the other side does not have at all has nothing to excuse.
        result = self.pair(placeholder("VB002", pServT="GOOSE"), "")
        difference = self.one(result, "ExtRef", "VB002")
        self.assertEqual(difference.verdict, "only_a")
        self.assertEqual(self.fields(difference),
                         {("LN", "CFG/LLN0", None), ("pServT", "GOOSE", None)})
        self.assertIsNone(self.noise(result, "edition"))


class TestDifferentIedNames(_Pair):
    """A device may run another IED's file, and be compared against the IED
    the project expects there: the names differ and the content still lines
    up, because no reference carries the IED name."""

    def side(self, name, val):
        return station(name=name, comm=comm(fx.connected_ap(name, body=ip("192.0.2.10"))),
                       lns=ggio(fx.doi("Ind1", fx.dai("dU", val=val))))

    def test_the_same_content_under_two_names_has_no_difference(self):
        result = self.compare(self.side("IED1", "x"), self.side("IED2", "x"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual(result.differences, ())
        self.assertEqual((result.a.ied_name, result.b.ied_name), ("IED1", "IED2"))

    def test_a_difference_is_found_under_the_shared_reference(self):
        result = self.compare(self.side("IED1", "x"), self.side("IED2", "y"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual(self.rows(result),
                         [("values", "DAI", "CFG/GGIO1.Ind1.dU", "different")])

    def test_each_side_names_itself_in_its_own_values(self):
        result = self.compare(self.side("IED1", "IED1CFG/LLN0.DS1"),
                              self.side("IED2", "IED2CFG/LLN0.DS1"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual(result.differences, ())
        self.assertIsNone(self.noise(result, "at_shorthand"))

    def test_the_shorthand_expands_to_the_name_of_its_own_side(self):
        result = self.compare(self.side("IED1", "@CFG/LLN0.DS1"),
                              self.side("IED2", "IED2CFG/LLN0.DS1"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "at_shorthand").count, 1)


class TestVendorMaterial(_Pair):
    """Foreign namespaces and `Private` elements are a vendor library's."""

    def test_private_elements_are_not_compared(self):
        def side(text):
            return station(ln0=fx.gse_control("GoCB1", "DS1", body=fx.private(
                "VENDOR-X", text)), lns=ggio(fx.private("VENDOR-X", text)))
        self.assertEqual(self.compare(side("1"), side("2")).differences, ())

    def test_foreign_attributes_and_elements_are_not_compared(self):
        def side(value):
            ns = f'xmlns:v="{VENDOR_NS}"'
            dai = f'<DAI name="dU" {ns} v:x="{value}"><Val>a</Val></DAI>'
            ext = f'<ExtRef intAddr="VB001" {ns} v:x="{value}"/>'
            block = (f'<GSEControl name="GoCB1" datSet="DS1" confRev="1">'
                     f'<v:Extra {ns} n="{value}"/></GSEControl>')
            return station(ln0=fx.inputs(ext) + block,
                           lns=ggio(fx.doi("Ind1", dai)))
        self.assertEqual(self.compare(side("1"), side("2")).differences, ())


class TestOrder(_Pair):
    def test_rows_come_by_category_then_by_reference(self):
        a = station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.10"))),
                    ln0=fx.gse_control("GoCB1", "DS1", conf_rev="1")
                    + fx.inputs(placeholder("VB002"), placeholder("VB001")),
                    lns=ggio(fx.doi("Ind2", fx.dai("dU", val="1"))
                             + fx.doi("Ind1", fx.dai("dU", val="1"))))
        b = station(comm=comm(fx.connected_ap("IED1", body=ip("192.0.2.11"))),
                    ln0=fx.gse_control("GoCB1", "DS1", conf_rev="2")
                    + fx.inputs(mapped("VB002"), mapped("VB001")),
                    lns=ggio(fx.doi("Ind2", fx.dai("dU", val="2"))
                             + fx.doi("Ind1", fx.dai("dU", val="2")))
                    + ggio(inst="2"))
        result = self.compare(a, b)
        self.assertEqual([(d.category, d.ref) for d in result.differences], [
            ("communication", "S1"),
            ("control", "CFG/LLN0.GoCB1"),
            ("subscriptions", "VB001"),
            ("subscriptions", "VB002"),
            ("model", "CFG/GGIO2"),
            ("values", "CFG/GGIO1.Ind1.dU"),
            ("values", "CFG/GGIO1.Ind2.dU"),
        ])
        self.assertEqual([d.ref for d in result.category("subscriptions")],
                         ["VB001", "VB002"])


class TestSupervision(_Pair):
    """`LGOS`/`LSVS` belong to the subscriptions they supervise."""

    def test_a_supervision_value_is_a_subscription_difference(self):
        result = self.compare(
            station(lns=fx.supervision(cb_ref="PUB1CFG/LLN0.GoCB1")),
            station(lns=fx.supervision(cb_ref="PUB1CFG/LLN0.GoCB2")))
        self.assertEqual(self.rows(result), [
            ("subscriptions", "DAI", "CFG/LGOS1.GoCBRef.setSrcRef", "different")])

    def test_a_supervision_node_on_one_side_only(self):
        result = self.compare(station(), station(lns=fx.supervision(
            ln_class="LSVS", cb_ref="MU1MU/LLN0.SV1")))
        self.assertEqual(self.rows(result),
                         [("subscriptions", "LN", "CFG/LSVS1", "only_b")])


class TestAtShorthand(_Pair):
    """Edition 2.1 lets ``@`` stand for the IED's own name in a value."""

    def pair(self, val_a, val_b):
        return self.compare(
            station(lns=ggio(fx.doi("Ind1", fx.dai("dU", val=val_a)))),
            station(lns=ggio(fx.doi("Ind1", fx.dai("dU", val=val_b)))))

    def test_the_shorthand_and_its_expansion_are_the_same_value(self):
        result = self.pair("@CFG/LLN0.DS1", "IED1CFG/LLN0.DS1")
        self.assertEqual(result.differences, ())
        noise = self.noise(result, "at_shorthand")
        self.assertEqual(noise.count, 1)
        self.assertEqual([(e.ref, e.name, e.a, e.b) for e in noise.examples],
                         [("CFG/GGIO1.Ind1.dU", "Val", "@CFG/LLN0.DS1",
                           "IED1CFG/LLN0.DS1")])

    def test_a_reference_to_a_logical_device_alone_is_shorthand_too(self):
        # `GrRef.setSrcRef` names a logical device and nothing in it, so the
        # expansion has no `/` after the device.
        result = self.pair("@CFG", "IED1CFG")
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "at_shorthand").count, 1)

    def test_either_side_may_write_the_shorthand(self):
        result = self.pair("IED1CFG/LLN0.DS1", "@CFG/LLN0.DS1")
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "at_shorthand").count, 1)

    def test_a_shorthand_that_expands_to_something_else_is_a_difference(self):
        result = self.pair("@CFG/LLN0.DS1", "IED1CFG/LLN0.DS2")
        self.assertEqual(self.rows(result),
                         [("values", "DAI", "CFG/GGIO1.Ind1.dU", "different")])
        self.assertIsNone(self.noise(result, "at_shorthand"))

    def test_another_ieds_name_is_not_the_expansion(self):
        # `IED1X` starts with `IED1`, and `XCFG` is not a logical device of
        # IED1: the value names another IED and must not be read as `@`.
        result = self.pair("@XCFG/LLN0.DS1", "IED1XCFG/LLN0.DS1")
        self.assertEqual(len(result.differences), 1)


class TestPServTServiceFollowsTheEditionRule(_Pair):
    """A service read from `pServT` is one an older file could not write."""

    def ref(self, **attrs):
        # An unknown publisher and no `serviceType`: only `pServT` says which
        # service the input takes.
        return mapped("VB001", ied="GONE", desc="52a", **attrs).replace(
            ' serviceType="GOOSE"', "")

    def test_a_service_known_only_from_pservt_is_not_held_against_an_older_file(self):
        result = self.compare(station(ln0=fx.inputs(self.ref(pServT="GOOSE"))),
                              station(ln0=fx.inputs(self.ref()), release=None))
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "edition").count, 1)
        # A file of the same edition could have written it, so there it is a
        # difference, in the source as in the attribute.
        result = self.compare(station(ln0=fx.inputs(self.ref(pServT="GOOSE"))),
                              station(ln0=fx.inputs(self.ref())))
        self.assertEqual(self.one(result, "ExtRef", "VB001").detail.changed,
                         ("service",))


class TestEmptyAddressingAttributes(_Pair):
    def ref(self, **attrs):
        return fx.ext_ref(intAddr="VB001", iedName="PUB1", ldInst="CFG",
                          lnClass="LLN0", doName="Mod", daName="stVal",
                          srcLDInst="CFG", srcLNClass="LLN0", srcCBName="GoCB1",
                          serviceType="GOOSE", desc="52a", **attrs)

    def test_an_empty_prefix_or_instance_is_the_same_as_none(self):
        # `LLN0` has no instance and few nodes a prefix; one tool writes the
        # attributes empty, another leaves them out.
        empty = self.ref(prefix="", lnInst="", srcPrefix="", srcLNInst="")
        result = self.compare(subscriber(empty), subscriber(self.ref()))
        self.assertEqual(result.differences, ())
        result = self.compare(subscriber(self.ref(prefix="")),
                              subscriber(self.ref(prefix="X")))
        self.assertEqual(self.fields(self.one(result, "ExtRef", "VB001")),
                         {("prefix", "", "X")})


class TestSchemaDefaults(_Pair):
    """An attribute left out takes its schema default; writing it out is not a
    change. The defaults are each side's own edition's."""

    EXPLICIT = (
        '<GSEControl name="GoCB1" datSet="DS1" appID="G1" confRev="1" desc=""'
        ' type="GOOSE" fixedOffs="false" securityEnable="None"/>'
        '<SampledValueControl name="SV1" datSet="DS1" smvID="SV1" confRev="1"'
        ' smpRate="80" nofASDU="1" multicast="true" smpMod="SmpPerPeriod"'
        ' securityEnable="None"><SmvOpts refreshTime="false"'
        ' sampleSynchronized="true" sampleRate="false" dataSet="false"'
        ' security="false" timestamp="false" synchSourceId="false"/>'
        '</SampledValueControl>'
        '<ReportControl name="RCB1" datSet="DS1" confRev="1" rptID="R1"'
        ' intgPd="0" buffered="false" bufTime="0" indexed="true">'
        '<TrgOps dchg="false" qchg="false" dupd="false" period="false" gi="true"/>'
        '<OptFields seqNum="false" timeStamp="false" dataSet="false"'
        ' reasonCode="false" dataRef="false" entryID="false" configRef="false"'
        ' bufOvfl="true"/><RptEnabled max="1" desc="">'
        '<ClientLN iedName="HMI" ldInst="LD0" prefix="" lnClass="IHMI" lnInst="1"/>'
        '</RptEnabled></ReportControl>'
        '<LogControl name="L1" datSet="DS1" logName="L1" intgPd="0"'
        ' logEna="true" reasonCode="true" bufTime="0" lnClass="LLN0" prefix=""/>'
        '<SettingControl numOfSGs="6" actSG="1" desc=""/>')
    IMPLICIT = (
        '<GSEControl name="GoCB1" datSet="DS1" appID="G1" confRev="1"/>'
        '<SampledValueControl name="SV1" datSet="DS1" smvID="SV1" confRev="1"'
        ' smpRate="80" nofASDU="1"><SmvOpts/></SampledValueControl>'
        '<ReportControl name="RCB1" datSet="DS1" confRev="1" rptID="R1">'
        '<TrgOps/><OptFields/><RptEnabled>'
        '<ClientLN iedName="HMI" ldInst="LD0" lnClass="IHMI" lnInst="1"/>'
        '</RptEnabled></ReportControl>'
        '<LogControl name="L1" datSet="DS1" logName="L1"/>'
        '<SettingControl numOfSGs="6"/>')

    def test_control_blocks_written_out_at_their_defaults_are_unchanged(self):
        result = self.compare(station(ln0=self.EXPLICIT), station(ln0=self.IMPLICIT))
        self.assertEqual(result.differences, ())
        # Not the default is still a change, reported as each file wrote it.
        result = self.compare(
            station(ln0=self.EXPLICIT.replace('buffered="false"', 'buffered="true"')),
            station(ln0=self.IMPLICIT))
        self.assertEqual(self.fields(self.one(result, "ReportControl", "CFG/LLN0.RCB1")),
                         {("buffered", "true", None)})

    def test_an_empty_description_is_the_default_one(self):
        # Edition 2 gives `desc` the default "" everywhere; an input whose
        # description is empty has none, and takes the publisher's.
        def side(desc):
            dataset = fx.dataset("DS1", fcdas=members("Ind1"), desc=desc)
            attr = "" if desc is None else f' desc="{desc}"'
            ref = mapped("VB001", **({} if desc is None else {"desc": desc}))
            return station(ln0=dataset + fx.inputs(ref),
                           lns=ggio(fx.doi("Ind1").replace("<DOI ", f"<DOI{attr} "))
                           .replace("<LN ", f"<LN{attr} "),
                           extra=publisher())
        self.assertEqual(self.compare(side(""), side(None)).differences, ())
        self.assertEqual(self.compare(side(None), side("")).differences, ())

    def test_an_instance_attribute_left_out_is_what_its_type_declares(self):
        # Edition 2 gives a `DAI`'s valKind and valImport no default and its
        # `DA`'s one: an instance that leaves them out takes the type's.
        def side(dai, da_extra=None):
            das = [dict(SPS_DAS[0]), dict(SPS_DAS[1], **(da_extra or {}))]
            return station(lns=ggio(fx.doi("Ind1", dai)), templates=pool(
                ggio_type("T_GGIO"), fx.do_type("T_SPS", "SPS", das=das)))
        written = '<DAI name="dU" valKind="Set" valImport="false"><Val>x</Val></DAI>'
        left_out = fx.dai("dU", val="x")
        self.assertEqual(self.compare(side(written), side(left_out)).differences, ())
        declared = {"valKind": "RO", "valImport": "true"}
        result = self.compare(side(written, declared), side(left_out, declared))
        self.assertEqual(self.fields(self.one(result, "DAI", "CFG/GGIO1.Ind1.dU")),
                         {("valKind", "Set", None), ("valImport", "false", None)})

    def test_an_edition_1_file_takes_edition_1s_defaults(self):
        # 1.7 gives a `DAI`'s valKind the default "Set" outright, whatever the
        # type declares; Edition 2 took that default away.
        def side(dai, version):
            das = [dict(SPS_DAS[0]), dict(SPS_DAS[1], valKind="RO")]
            return station(lns=ggio(fx.doi("Ind1", dai)), version=version,
                           revision=None, release=None, templates=pool(
                               ggio_type("T_GGIO"), fx.do_type("T_SPS", "SPS", das=das)))
        written = '<DAI name="dU" valKind="Set"><Val>x</Val></DAI>'
        left_out = fx.dai("dU", val="x")
        self.assertEqual(self.compare(side(written, None), side(left_out, None))
                         .differences, ())

    def test_a_type_attribute_left_at_its_default_is_the_same_type(self):
        explicit = fx.do_type("T_SPS", "SPS", das=[
            dict(SPS_DAS[0], dchg="false", qchg="false", dupd="false", count="0",
                 valKind="Set", valImport="false"), SPS_DAS[1]])
        lnode = ggio_type("T_GGIO").replace('type="T_SPS"/>', 'type="T_SPS" transient="false"/>')
        result = self.compare(
            station(lns=ggio(), templates=pool(lnode, explicit)),
            station(lns=ggio(), templates=pool(ggio_type("T_GGIO"),
                                               fx.do_type("T_SPS", "SPS", das=SPS_DAS))))
        self.assertEqual(result.differences, ())


class TestEditionOnlyOptions(_Pair):
    def test_a_sampled_value_option_an_older_file_could_not_write_is_noise(self):
        # 2007B4 added `SmvOpts@synchSourceId`.
        def side(opts, **edition):
            return station(ln0=fx.smv_control("SV1", "DS1", body=fx.smv_opts(**opts)),
                           **edition)
        result = self.compare(side({"synchSourceId": "true"}),
                              side({}, release=None))
        self.assertEqual(result.differences, ())
        self.assertEqual(
            [(e.ref, e.name, e.a, e.b) for e in self.noise(result, "edition").examples],
            [("CFG/LLN0.SV1", "SmvOpts.synchSourceId", "true", None)])


class TestHexadecimalAddresses(_Pair):
    def test_letter_case_in_a_hexadecimal_parameter_is_not_a_change(self):
        def side(mac, appid, vlan):
            return station(comm=comm(fx.connected_ap("IED1", body=fx.gse(
                "CFG", "GoCB1", fx.address(MAC_Address=mac, APPID=appid,
                                           VLAN_ID=vlan)))))
        result = self.compare(side("01-0c-cd-01-00-0a", "00ab", "00a"),
                              side("01-0C-CD-01-00-0A", "00AB", "00A"))
        self.assertEqual(result.differences, ())
        result = self.compare(side("01-0c-cd-01-00-0a", "00ab", "00a"),
                              side("01-0C-CD-01-00-0B", "00AB", "00A"))
        self.assertEqual(self.fields(self.one(result, "GSE", "CFG/LLN0.GoCB1")),
                         {("MAC-ADDRESS", "01-0c-cd-01-00-0a", "01-0C-CD-01-00-0B")})


class TestInputsByNode(_Pair):
    """An input belongs to a logical node; the node is part of what it is."""

    def test_an_input_that_moved_to_another_node_says_so(self):
        result = self.compare(
            station(ln0=fx.inputs(mapped("VB001", desc="52a")), lns=ggio(),
                    extra=publisher()),
            station(lns=ggio(fx.inputs(mapped("VB001", desc="52a"))),
                    extra=publisher()))
        difference = self.one(result, "ExtRef", "VB001")
        self.assertEqual((difference.verdict, difference.detail.changed),
                         ("different", ()))
        self.assertEqual(self.fields(difference),
                         {("LN", "CFG/LLN0", "CFG/GGIO1")})

    def test_an_address_repeated_across_nodes_pairs_by_node(self):
        def side(*insts):
            return station(lns="".join(
                ggio(fx.inputs(mapped("VB001", do=f"Ind{inst}", desc="x")), inst=inst)
                for inst in insts), extra=publisher())
        # The same two inputs, their nodes declared in the other order.
        result = self.compare(side("1", "2"), side("2", "1"))
        self.assertEqual(result.differences, ())
        result = self.compare(side("1", "2"), side("1"))
        self.assertEqual(self.rows(result), [
            ("subscriptions", "ExtRef", "VB001 in CFG/GGIO2", "only_a"),
            ("model", "LN", "CFG/GGIO2", "only_a")])


class TestOwnDataUnderTwoNames(_Pair):
    """An input bound to the IED's own data names the IED, by name or by `@`:
    under two IED names it is still the same input."""

    def side(self, name, ied_name, service="GOOSE", **attrs):
        if service is not None:
            attrs["serviceType"] = service
        ref = fx.ext_ref(iedName=ied_name, ldInst="CFG", lnClass="GGIO", lnInst="1",
                         doName="Ind1", daName="stVal", srcLDInst="CFG",
                         srcLNClass="LLN0", srcCBName="GoCB1", **attrs)
        return station(name=name, ln0=fx.inputs(ref) + fx.gse_control("GoCB1", "DS1"),
                       lns=ggio(fx.doi("Ind1").replace("<DOI ", '<DOI desc="Own" ')))

    def compare_names(self, a_text, b_text, **kwargs):
        return self.compare(a_text, b_text, ied_a="IED1", ied_b="IED2", **kwargs)

    def test_an_input_bound_to_its_own_ied_is_the_same_under_either_name(self):
        result = self.compare_names(self.side("IED1", "IED1", intAddr="VB001"),
                                    self.side("IED2", "IED2", intAddr="VB001"))
        self.assertEqual(result.differences, ())

    def test_the_relative_spelling_is_the_shorthand(self):
        result = self.compare_names(self.side("IED1", "@", intAddr="VB001"),
                                    self.side("IED2", "IED2", intAddr="VB001"))
        self.assertEqual(result.differences, ())
        self.assertEqual(self.noise(result, "at_shorthand").count, 1)

    def test_an_own_source_is_resolved_in_its_own_document(self):
        # The reference document holds an unrelated IED2, publishing a GoCB1
        # of another kind; the device's own IED2 is in the device's file.
        unrelated = publisher(name="IED2", cb="SampledValueControl", desc="Unrelated")
        a = station(name="IED1", ln0=fx.inputs(placeholder("VB001")), extra=unrelated)
        b = self.side("IED2", "IED2", service=None, intAddr="VB001")
        source = self.one(self.compare_names(a, b), "ExtRef", "VB001").detail.b
        self.assertEqual((source.service, source.desc), ("GOOSE", "Own"))

    def test_an_own_input_with_no_internal_address_pairs_under_either_name(self):
        result = self.compare_names(self.side("IED1", "IED1"), self.side("IED2", "IED2"))
        self.assertEqual(result.differences, ())


class TestIdentifiersUnderTwoNames(_Pair):
    def side(self, name, prefix):
        return station(name=name, ln0=(
            f'<GSEControl name="GoCB1" datSet="DS1" appID="{prefix}_GO1" confRev="1"/>'
            f'<SampledValueControl name="SV1" datSet="DS1" smvID="{prefix}_SV1"'
            f' confRev="1" smpRate="80" nofASDU="1"><SmvOpts/></SampledValueControl>'
            f'<ReportControl name="URCB1" datSet="DS1" confRev="1"'
            f' rptID="{prefix}CFG/LLN0$RP$URCB1"><OptFields/></ReportControl>'))

    def test_an_identifier_built_on_the_ied_name_follows_the_name(self):
        result = self.compare(self.side("IED1", "IED1"), self.side("IED2", "IED2"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual(result.differences, ())

    def test_the_same_identifier_text_under_two_names_is_a_change(self):
        # On IED2, `IED1_GO1` is built on another IED's name.
        result = self.compare(self.side("IED1", "IED1"), self.side("IED2", "IED1"),
                              ied_a="IED1", ied_b="IED2")
        self.assertEqual([d.kind for d in result.differences],
                         ["GSEControl", "SampledValueControl", "ReportControl"])


class TestSameTextUnderTwoNames(_Pair):
    def test_one_reference_text_naming_two_devices_is_a_change(self):
        # `IED1CFG/LLN0.GoCB1` is IED1's own block in IED1's file, and a
        # foreign IED's in IED2's.
        def side(name):
            return station(name=name, lns=ggio(fx.doi("Ind1", fx.dai(
                "dU", val="IED1CFG/LLN0.GoCB1"))))
        result = self.compare(side("IED1"), side("IED2"), ied_a="IED1", ied_b="IED2")
        self.assertEqual(self.rows(result),
                         [("values", "DAI", "CFG/GGIO1.Ind1.dU", "different")])


def nested_types(depth, width):
    """An `LLN0` type whose `Mod.stVal` is ``depth`` structures deep, each
    holding ``width`` members of the next: ``width ** depth`` leaves if the
    structure is expanded, ``depth`` types if it is not. Every member carries
    a short address, for a reader to count."""
    das = [fx.da_type(f"S{k}", bdas=[
        {"name": f"m{i}", "bType": "Struct", "type": f"S{k + 1}", "sAddr": f"a{k}"}
        for i in range(width)]) for k in range(depth)]
    das.append(fx.da_type(f"S{depth}", bdas=[
        {"name": "v", "bType": "BOOLEAN", "sAddr": "leaf"}]))
    return fx.templates(
        fx.lnode_type("T_LLN0", "LLN0", dos=[("Mod", "T_DEEP")]),
        fx.do_type("T_DEEP", "INC", das=[
            {"name": "stVal", "fc": "ST", "bType": "Struct", "type": "S0"}]),
        *das)


class TestAdversarialTypes(_Pair):
    """Type declarations come from the files compared; a crafted file must not
    make a comparison exponential or exhaust the stack."""

    def test_comparing_types_costs_their_number_not_their_expansion(self):
        # A short address the reader returns as an object that counts how
        # often it is compared: the comparison's work, observed through the
        # public API. Expanded, 16 levels of two members are 65,536 leaves.
        calls = [0]

        class Counted(str):
            __hash__ = str.__hash__

            def __eq__(self, other):
                calls[0] += 1
                return str.__eq__(self, other)

        def reader(el):
            value = el.get("sAddr")
            return None if value is None else Counted(value)

        text = station(templates=nested_types(16, 2))
        result = self.compare(text, text, short_address=reader)
        self.assertEqual(result.differences, ())
        self.assertLess(calls[0], 20 * 16)

    def test_a_type_nested_deeper_than_the_cap_is_refused(self):
        # The cap is 32 types from an `LNodeType` down, against 5 measured on
        # a 400-type project SCD. `LNodeType` and `DOType` are two of them.
        within = station(templates=nested_types(29, 1))
        self.assertEqual(self.compare(within, within).differences, ())
        beyond = station(templates=nested_types(30, 1))
        with self.assertRaises(SclError):
            self.compare(beyond, beyond)

    def test_a_chain_far_beyond_the_cap_is_refused_not_a_recursion_error(self):
        deep = station(templates=nested_types(2000, 1))
        with self.assertRaises(SclError):
            self.compare(deep, deep)


def nested(tag, depth, inner="", **attrs):
    """``depth`` ``tag`` elements, one inside the next, ``inner`` innermost."""
    attr = "".join(f' {k}="{v}"' for k, v in attrs.items())
    return f"<{tag}{attr}>" * depth + inner + f"</{tag}>" * depth


class TestAdversarialNesting(_Pair):
    """Element nesting comes from the files compared too: past the cap a
    comparison refuses with `SclError` rather than exhaust the stack. The cap
    is 128 elements, against 11 for a whole real document."""

    def test_structures_nested_past_the_cap_are_refused(self):
        def side(depth):
            return station(lns=ggio(fx.doi("Ind1", nested(
                "SDI", depth, fx.dai("x", val="1"), name="s"))))
        self.assertEqual(self.compare(side(100), side(100)).differences, ())
        with self.assertRaises(SclError):
            self.compare(side(1000), side(1000))

    def test_a_type_element_nested_past_the_cap_is_refused(self):
        def side(depth):
            sps = ('<DOType id="T_SPS" cdc="SPS"><DA name="stVal" fc="ST"'
                   f' bType="BOOLEAN">{nested("X", depth)}</DA></DOType>')
            return station(lns=ggio(), templates=pool(ggio_type("T_GGIO"), sps))
        self.assertEqual(self.compare(side(100), side(100)).differences, ())
        with self.assertRaises(SclError):
            self.compare(side(1000), side(1000))

    def test_nesting_through_types_is_refused_whichever_node_reaches_them_first(self):
        # `T_SPS` nests `elements` deep; `T_GGIO` reaches it directly and
        # `T_CHAIN` through 5 more DOTypes, 2 elements each. Once one node has
        # built `T_SPS`, the next finds it ready-made: the refusal still holds.
        def side(elements, first, second):
            sps = ('<DOType id="T_SPS" cdc="SPS"><DA name="stVal" fc="ST"'
                   f' bType="BOOLEAN">{nested("X", elements)}</DA></DOType>')
            chain = [fx.do_type(f"C{k}", sdos=[("s", f"C{k + 1}" if k < 4 else "T_SPS")])
                     for k in range(5)]
            return station(
                lns=ggio(ln_type=first) + ggio(inst="2", ln_type=second),
                templates=pool(ggio_type("T_GGIO"), ggio_type("T_CHAIN", sps="C0"),
                               sps, *chain))
        for order in (("T_GGIO", "T_CHAIN"), ("T_CHAIN", "T_GGIO")):
            # The chain reaches 3 + elements + 10 deep, the direct type 3 + elements.
            self.assertEqual(self.compare(side(110, *order), side(110, *order)).differences, ())
            with self.assertRaises(SclError, msg=order):
                self.compare(side(120, *order), side(120, *order))

    def test_a_control_block_nested_past_the_cap_is_refused(self):
        def side(depth):
            return station(ln0=fx.gse_control("GoCB1", "DS1", body=nested("Protocol", depth)))
        self.assertEqual(self.compare(side(100), side(100)).differences, ())
        with self.assertRaises(SclError):
            self.compare(side(1000), side(1000))


class TestTextAfterAComment(_Pair):
    """The parser keeps comments, so text a comment interrupts is the
    comment's tail. It is still the element's text; the comment's is not."""

    def test_a_value_after_a_comment_is_the_value(self):
        def side(val):
            return station(lns=ggio(fx.doi("Ind1", f'<DAI name="dU"><Val>{val}</Val></DAI>')))
        result = self.compare(side("<!-- note -->10"), side("20"))
        self.assertEqual(self.fields(self.one(result, "DAI", "CFG/GGIO1.Ind1.dU")),
                         {("Val", "10", "20")})
        self.assertEqual(self.compare(side("<!-- note -->10"), side("10")).differences, ())

    def test_type_text_after_a_comment_is_structure(self):
        def side(*labels):
            enum = "".join(f'<EnumVal ord="{i}">{label}</EnumVal>'
                           for i, label in enumerate(labels))
            return station(templates=fx.templates(
                *COMMON_TYPES[:2], f'<EnumType id="E_ctl">{enum}</EnumType>'))
        result = self.compare(side("status-only", "<!-- a -->direct"),
                              side("status-only", "<!-- a -->sbo"))
        self.assertEqual(self.rows(result), [("model", "lnType", "CFG/LLN0", "different")])
        # The comment's own text is not the type's.
        self.assertEqual(self.compare(side("status-only", "<!-- a -->direct"),
                                      side("status-only", "<!-- b -->direct")).differences, ())

    def test_control_block_text_after_a_comment_is_the_text(self):
        def side(comment):
            return station(ln0=fx.gse_control("GoCB1", "DS1", body=(
                f'<IEDName>{comment}IED2</IEDName>'
                f'<Protocol mustUnderstand="true">{comment}R-GOOSE</Protocol>')))
        self.assertEqual(self.compare(side("<!-- c -->"), side("")).differences, ())


class TestEmptyAddressingAcrossEditions(_Pair):
    def test_an_empty_prefix_is_none_whatever_either_edition_defaults(self):
        # 1.7 gives `ExtRef@prefix` the default ""; Edition 2 gives it none.
        # Empty and absent are the same either way.
        edition_1 = {"version": None, "revision": None, "release": None}
        edition_2 = {"release": None}
        for empty, absent in ((edition_1, edition_2), (edition_2, edition_1)):
            result = self.compare(
                station(ln0=fx.inputs(placeholder("VB001", prefix="")), **empty),
                station(ln0=fx.inputs(placeholder("VB001")), **absent))
            self.assertEqual(result.differences, (), empty)


if __name__ == "__main__":
    unittest.main()
