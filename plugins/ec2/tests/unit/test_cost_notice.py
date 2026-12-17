"""EC2 declares a cost notice shown before `create` (spec 039 FR-031)."""

from __future__ import annotations

from remo_provider_ec2.descriptor import COST_NOTICE, DESCRIPTOR


def test_descriptor_declares_the_notice():
    assert DESCRIPTOR.cost_notice == COST_NOTICE


def test_notice_names_stop_and_destroy_and_storage():
    for word in ("stop", "destroy", "snapshots", "EBS", "docs/costs.md"):
        assert word in COST_NOTICE
