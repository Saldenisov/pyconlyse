"""Directional statistics can be replayed independently of the laser controller."""

import pytest

from DeviceServers.control.laser_pointing.adaptive_probes import direction_order, update_probe_statistics


def test_rank_observations_per_axis_and_sign_with_stable_ties():
    model = {"axes": {}}
    roles = ("horizontal", "vertical")
    initial = [(1., 0.), (-1., 0.), (0., 1.), (0., -1.)]
    assert direction_order(model, roles) == initial
    for dy, after in [(-2., 4.), (-1., 7.), (1., 9.)]:
        update_probe_statistics(
            model, actuator_roles=roles, deltas=(0., dy), displacement=abs(dy),
            visible=True, maximum_step=2., score_before=8., score_after=after, config={},
        )
    assert direction_order(model, roles) == [initial[3], initial[0], initial[1], initial[2]]
    assert list(model["axes"]) == ["vertical"]
    stats = model["axes"]["vertical"]["negative"]
    assert stats["mean_improvement_per_step"] == 1.5
    assert stats["mean_improvement_per_step_samples"] == 2
    assert model["successful_probes"] == 3


@pytest.mark.parametrize(("minimum", "expected"), [(0.125, 0.25), (2., 0.5)])
def test_visibility_loss_backoff_never_exceeds_device_limit(minimum, expected):
    model = {"axes": {}, "safe_step": 4.}
    step, improvement = update_probe_statistics(
        model, actuator_roles=("X", "Y"), deltas=(0.5, 0.), displacement=0.5,
        visible=False, maximum_step=0.5, score_before=8., score_after=None,
        config={"adaptive_min_step": minimum},
    )
    assert step == expected
    assert improvement is None
    assert model["axes"]["X"]["positive"] == {"probes": 1, "visible_probes": 0, "lost_beam_probes": 1}
    assert model["failed_visibility_probes"] == 1
