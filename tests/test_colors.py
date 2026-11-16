from types import SimpleNamespace

import numpy as np
from spectra.core.model import Spectrum
from spectra.ui import colors
from spectra.ui.controller import AppController


def make_spectrum(name="s", color=None):
    x = np.array([400.0, 500.0, 600.0])
    y = np.array([1.0, 2.0, 3.0])
    return Spectrum(name=name, wl=x, values=y, color=color)


def test_normalize_hex_accepts_hashless_and_rejects_invalid():
    assert colors.normalize_hex("#A1B2C3") == "#a1b2c3"
    assert colors.normalize_hex("a1b2c3") == "#a1b2c3"
    assert colors.normalize_hex("  #ffffff  ") == "#ffffff"
    assert colors.normalize_hex("#fff") is None
    assert colors.normalize_hex("red") is None
    assert colors.normalize_hex(None) is None


def test_gradient_presets_are_valid_and_sampled():
    assert len(colors.GRADIENT_PRESETS) >= 5
    for preset in colors.GRADIENT_PRESETS:
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            assert colors.normalize_hex(colors.sample_gradient(preset, t)) is not None
    values = colors.gradient_colors("viridis", 6)
    assert len(values) == 6
    assert values[0] != values[-1]
    assert colors.gradient_colors("viridis", 6, reverse=True) == list(reversed(values))


def test_gradient_edge_counts():
    assert colors.gradient_colors("plasma", 0) == []
    one = colors.gradient_colors("plasma", 1)
    assert len(one) == 1
    assert one[0] == colors.sample_gradient("plasma", 0.5)


def test_resolver_prefers_custom_color_and_keeps_auto_order():
    first = make_spectrum("a", "#ABCDEF")
    second = make_spectrum("b")
    third = make_spectrum("c", "not-a-color")
    resolved = colors.resolve_spectrum_colors([first, second, third], ("#111111", "#222222"))
    assert resolved[first.id] == "#abcdef"
    assert resolved[second.id] == "#222222"
    assert resolved[third.id] == "#111111"


def test_spectrum_copy_preserves_color():
    original = make_spectrum("a", "#123456")
    copied = original.copy()
    assert copied.id != original.id
    assert copied.color == "#123456"


def test_nearest_gradient_t_handles_custom_and_invalid():
    assert 0.0 <= colors.nearest_gradient_t("viridis", "#440154") <= 0.1
    assert 0.9 <= colors.nearest_gradient_t("viridis", "#fde725") <= 1.0
    assert colors.nearest_gradient_t("viridis", "invalid") == 0.5


def test_controller_color_change_only_notifies_colors():
    controller = AppController(SimpleNamespace())
    spectrum = make_spectrum("a")
    controller.state.spectra = [spectrum]
    notifications = []
    controller.on_state_changed = notifications.append
    before = spectrum.values.copy()

    changed = controller.set_curve_colors({spectrum.id: "#ff0000"})

    assert changed == 1
    assert spectrum.color == "#ff0000"
    assert np.array_equal(spectrum.values, before)
    assert controller.undo_stack == []
    assert notifications == ["colors"]

    assert controller.set_curve_colors({spectrum.id: None}) == 1
    assert spectrum.color is None
    assert controller.set_curve_colors({spectrum.id: None}) == 0
