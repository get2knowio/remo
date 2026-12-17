"""Hetzner declares a cost notice shown before `create` (spec 039 FR-031)."""

from __future__ import annotations

from remo_provider_hetzner.descriptor import COST_NOTICE, DESCRIPTOR


def test_descriptor_declares_the_notice():
    assert DESCRIPTOR.cost_notice == COST_NOTICE


def test_notice_says_a_powered_off_server_still_bills():
    for word in ("powered off", "destroy", "snapshots", "docs/costs.md"):
        assert word in COST_NOTICE
