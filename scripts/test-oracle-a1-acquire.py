"""Offline regression tests for a single, zero-cost acquisition."""
import importlib
import os
from types import SimpleNamespace as N
import unittest
from unittest.mock import Mock, patch
import oci

a = importlib.import_module("oracle-a1-acquire")
cfg = {}
domains = ["test:UK-LONDON-1-" + s for s in a.DOMAINS]
subnet = N(id="test-subnet", availability_domain=None)


def error(status, code, message):
    return oci.exceptions.ServiceError(status, code, {}, message)


class Acquisition(unittest.TestCase):
    def setUp(self):
        os.environ["GITHUB_RUN_ID"] = "42"
        self.client = Mock()
        for name, kwargs in [
            ("client", {"return_value": self.client}), ("free_plan", {}),
            ("inventory", {"return_value": ([], 100, domains)}),
            ("provisioning_inputs", {"return_value": ("test", subnet, "ssh-ed25519 test", "test-image")})]:
            m = patch.object(a, name, **kwargs)
            setattr(self, "mock_" + name, m.start())
            self.addCleanup(m.stop)
        self.client.get_resource_availability.return_value.data.available = 12

    def test_exact_request_and_domain_fallback(self):
        self.client.launch_instance.side_effect = [error(500, "InternalError", "Out of host capacity."),
                                                    N(data=N(id="receipt"))]
        self.assertEqual(a.acquire(cfg), ("accepted", "receipt"))
        calls = self.client.launch_instance.call_args_list
        self.assertEqual([c.args[0].availability_domain for c in calls], domains)
        self.assertNotEqual(calls[0].kwargs["opc_retry_token"], calls[1].kwargs["opc_retry_token"])
        for c in calls:
            d = c.args[0]
            self.assertEqual((d.shape, d.shape_config.ocpus, d.shape_config.memory_in_gbs), (a.SHAPE, 2, 12))
            self.assertEqual(d.source_details.boot_volume_size_in_gbs, 50)
            self.assertIsNone(d.fault_domain)
            self.assertFalse(d.create_vnic_details.assign_public_ip)

    def test_both_domains_full(self):
        self.client.launch_instance.side_effect = error(500, "InternalError", "Out of host capacity.")
        self.assertEqual(a.acquire(cfg), ("no_capacity", None))
        self.assertEqual(self.client.launch_instance.call_count, 2)

    def test_first_acceptance_stops(self):
        self.client.launch_instance.return_value.data.id = "created"
        self.assertEqual(a.acquire(cfg), ("accepted", "created"))
        self.client.launch_instance.assert_called_once()

    def test_unknown_outcome_stops(self):
        for exc in [TimeoutError(), error(500, "InternalError", "Other server error")]:
            self.client.launch_instance.reset_mock()
            self.client.launch_instance.side_effect = exc
            with self.assertRaises(a.Uncertain):
                a.acquire(cfg)
            self.client.launch_instance.assert_called_once()

    def test_rate_limit_stops_domain_fallback(self):
        self.client.launch_instance.side_effect = error(429, "TooManyRequests", "Rate limited")
        self.assertEqual(a.acquire(cfg), ("rate_limited", 900))
        self.client.launch_instance.assert_called_once()

    def test_free_limits_and_existing_target(self):
        self.mock_inventory.return_value = ([], 151, domains)
        with self.assertRaises(a.Blocked):
            a.acquire(cfg)
        existing = N(display_name=a.NAME, shape=a.SHAPE, shape_config=N(ocpus=2, memory_in_gbs=12),
                     freeform_tags={"AcquisitionRequest":a.TAG}, lifecycle_state="RUNNING", id="existing")
        self.mock_inventory.return_value = ([(a.REGION, existing)], 150, domains)
        self.assertEqual(a.acquire(cfg), ("accepted", "existing"))
        existing.freeform_tags = {}
        with self.assertRaises(a.Blocked):
            a.acquire(cfg)
        self.client.launch_instance.assert_not_called()

    def test_no_launch_on_quota_or_subscription_failure(self):
        self.client.get_resource_availability.return_value.data.available = 0
        with self.assertRaises(a.Blocked):
            a.acquire(cfg)
        self.mock_free_plan.side_effect = a.Blocked("Plan unverified")
        with self.assertRaises(a.Blocked):
            a.acquire(cfg)
        self.client.launch_instance.assert_not_called()


class Eligibility(unittest.TestCase):
    def test_verified_plan_and_rejected_alternatives(self):
        good = dict(plan_type="FREE_TIER", upgrade_state="PROMO", is_intent_to_pay=False, time_plan_upgrade=None)
        with patch.object(a, "client"), patch.object(a, "pages") as pages:
            pages.return_value = N(items=[N(**good)])
            a.free_plan({})
            for change in [dict(plan_type="PAYG"), dict(is_intent_to_pay=True), dict(upgrade_state="SUBMITTED"),
                           dict(time_plan_upgrade="2026-01-01")]:
                pages.return_value = [N(**(good | change))]
                with self.assertRaises(a.Blocked):
                    a.free_plan({})
            pages.return_value = []
            with self.assertRaises(a.Blocked):
                a.free_plan({})


if __name__ == "__main__":
    unittest.main()
