"""Gateway configuration for weighted canary routing (MF-061)."""

import pytest

from mlops_platform.canary import Route, render_config
from mlops_platform.errors import LifecycleError


def test_weights_follow_the_split():
    config = render_config(Route("mlops-a", "mlops-b", 10))
    assert "server mlops-a.mlops.svc.cluster.local:80 weight=90;" in config
    assert "server mlops-b.mlops.svc.cluster.local:80 weight=10;" in config
    assert "X-Mlops-Upstream" in config


def test_zero_and_full_shares_route_to_one_service():
    only_champion = render_config(Route("mlops-a", "mlops-b", 0))
    assert "mlops-b" not in only_champion.split("upstream inference")[1]
    only_challenger = render_config(Route("mlops-a", "mlops-b", 100))
    assert "mlops-a.mlops" not in only_challenger


@pytest.mark.parametrize("route", [Route("a", "b", 101), Route("a", None, 10)])
def test_invalid_splits_are_rejected(route):
    with pytest.raises(LifecycleError):
        render_config(route)
