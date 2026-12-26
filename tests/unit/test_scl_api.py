# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Guilherme Marini
#
# This file is part of py61850. It is free software under the GNU Affero
# General Public License v3 or later; see LICENSE. A commercial licence,
# for use in software you do not wish to release under the AGPL, is
# available from the copyright holder -- see COMMERCIAL.md.
"""What `py61850.scl` exports, and the import boundary it must not cross."""

import os
import subprocess
import sys
import unittest

import py61850
import py61850.scl as scl

_ENV = dict(os.environ)
_ENV["PYTHONPATH"] = os.pathsep.join(
    [os.path.dirname(os.path.dirname(py61850.__file__))] + sys.path[:1])


class TestSurface(unittest.TestCase):
    def test_all_names_exist(self):
        for name in scl.__all__:
            self.assertTrue(hasattr(scl, name), name)

    def test_expected_surface(self):
        self.assertEqual(sorted(scl.__all__), sorted([
            "SclDocument", "Header",
            "DtdNotAllowed", "reject_dtd_in_file", "reject_dtd_in_bytes",
            "TemplatePool", "LNodeTypeSpec", "DoTypeSpec", "AttributeSpec",
            "Communication", "SubNetwork", "ConnectedAP", "Address",
            "ControlBlockAddress",
            "IedHeader", "Ied", "AccessPoint", "Server", "LDevice",
            "LogicalNode", "DataObject", "DataAttribute",
            "DataSet", "FCDA", "ControlBlock", "SettingControl", "ExtRef",
            "CONTROL_BLOCK_TAGS",
            "strip_ns", "iter_local", "children_local", "privates_of",
            "Insert", "Remove", "SetAttributes", "SetTextContent",
            "EditRejected",
            "reference_for", "may_contain", "content_model",
            "Connection", "TypeRestriction", "subscribe", "unsubscribe",
            "is_subscribed", "fcda_meets_ext_ref_restrictions",
            "ext_ref_type_restrictions", "fcda_type",
            "match_data_attributes", "match_src_attributes",
            "source_control_block", "fcda_covers_ext_ref",
            "control_blocks", "find_control_block_subscription",
            "control_block_obj_ref", "path_id", "control_block_gse_or_smv",
            "updated_conf_rev", "CONF_REV_STEP",
            "update_dat_set", "remove_control_block",
            "can_add_data_set", "create_data_set", "update_data_set",
            "remove_data_set", "can_add_fcda", "max_attributes",
            "MaxAttributes", "fcda_subscriptions", "remove_fcda",
            "updated_conf_rev_edits",
            "can_add_report_control", "create_report_control",
            "update_report_control", "max_report_control", "MaxReportControl",
            "number_report_control_instances", "ReportControlInstances",
            "can_add_sampled_value_control", "create_sampled_value_control",
            "update_sampled_value_control",
            "create_gse", "create_smv", "change_gse_content",
            "change_smv_content", "change_gse_or_smv_address",
            "connected_ap_for",
            "insert_ied", "update_ied", "remove_ied", "IED_NAME_ELEMENTS",
            "ORPHAN_IED_NAME",
            "SUPERVISION_LN_CLASSES", "SUPERVISION_REFERENCE_DOS",
            "Supervision", "MaxSupervision", "supervision_ln_class",
            "max_supervision", "is_src_ref_editable",
            "can_instantiate_supervision", "instantiate_supervision",
            "can_remove_supervision", "remove_supervision", "LN_INST_RANGE",
            "same_data_type", "lnode_type_conflicts", "TypeImport",
            "import_lnode_types", "update_lnode_type", "remove_data_type",
            "DATA_TYPE_TAGS", "ON_CONFLICT",
            "update_substation", "update_voltage_level", "update_bay",
            "remove_process_element", "TERMINAL_ELEMENTS",
            "CONTAINER_NAME_ATTRIBUTES", "PROCESS_SECTIONS",
            "prune_lnode_specification", "SPECIFICATION_NS",
            "SPECIFICATION_ELEMENTS",
            "next_mac_address", "next_app_id", "next_ln_inst",
            "unique_element_name", "MAC_ADDRESS_PREFIXES", "APP_ID_RANGES",
            "LN_INST_ELEMENTS", "SERVICE_TYPES",
            "ALLOCATED_NAME_PREFIX", "ALLOCATED_NAME_SUFFIX_START",
            "compare_ied", "IedComparison", "SideSummary", "Difference",
            "FieldChange", "ExtRefSource", "ExtRefDetail", "DataSetDetail",
            "LnTypeDetail", "ShortAddressDifference", "Noise", "NoiseExample",
            "COMPARE_CATEGORIES", "NOISE_KINDS",
        ]))

    def test_the_dtd_refusal_is_public(self):
        # It was private in the library this moved from, and a consumer in
        # another repository was importing it through the underscore anyway.
        self.assertIs(scl.DtdNotAllowed, py61850.scl._xmlsafe.DtdNotAllowed)


class TestImportBoundary(unittest.TestCase):
    def test_importing_py61850_still_does_not_pull_in_scl(self):
        # The MMS client has to keep installing and running unprivileged on
        # any OS; the SCL package is reached explicitly or not at all.
        code = ("import sys; import py61850; "
                "print([m for m in sys.modules if m.startswith('py61850.scl')])")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=_ENV)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "[]")

    def test_scl_does_no_io_on_import(self):
        code = ("import socket; socket.socket = None; "
                "import py61850.scl as s; print(len(s.__all__))")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=_ENV)
        self.assertEqual(out.returncode, 0, out.stderr)


if __name__ == "__main__":
    unittest.main()
