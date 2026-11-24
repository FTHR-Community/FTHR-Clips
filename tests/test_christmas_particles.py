"""Motion properties, coverage and bounded particle cost."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.christmas.particles import ParticleField


def test_snow_covers_interior_and_falls_at_varied_speeds():
    field = ParticleField(12)
    field.advance(1440, 900, True)
    assert sum(200 < p['x'] < 1200 and 150 < p['y'] < 750 for p in field.particles) > 20
    positions = [(p['x'], p['y']) for p in field.particles]
    field.advance(1440, 900, True, .05)
    distances = [p['y'] - old[1] for p, old in zip(field.particles, positions, strict=True)]
    assert min(distances) > 0
    assert max(distances) - min(distances) > 1
    assert len({round(p['phase'], 2) for p in field.particles}) > 50


def test_fireflies_fade_pause_respawn_and_do_not_fall():
    field = ParticleField(14)
    field.advance(1440, 900, False)
    particle = field.particles[0]
    for age, visible in ((-.2, False), (0, False), (particle['life'] / 2, True), (particle['life'], False)):
        particle['age'] = age
        assert (field.opacity(particle, False) > .5) == visible
    old_position = particle['x'], particle['y']
    field.advance(1440, 900, False, .05)
    replacement = field.particles[0]
    assert replacement['age'] < 0
    assert (replacement['x'], replacement['y']) != old_position
    assert any(p['vy'] < 0 for p in field.particles)
    assert any(p['vy'] > 0 for p in field.particles)


def test_mode_resize_and_pause_are_bounded():
    field = ParticleField(3)
    field.advance(8000, 8000, True)
    assert len(field.particles) == 140
    before = [p.copy() for p in field.particles]
    field.advance(8000, 8000, True, 0)
    assert field.particles == before
    field.advance(8000, 8000, False)
    assert len(field.particles) == 38
    field.advance(320, 240, False, 100)
    assert len(field.particles) == 7
    assert all(0 <= p['x'] <= 320 and 0 <= p['y'] <= 240 for p in field.particles)
