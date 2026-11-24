
import math
import random


class ParticleField:
    def __init__(self, seed=None):
        self.random = random.Random(seed)
        self.particles = []
        self.size = (0, 0)
        self.outdoors = None
        self.time = 0.0

    def spawn(self, width, height, outdoors, initial=False):
        rng = self.random
        life = rng.uniform(2.2, 5.5)
        return dict(x=rng.uniform(0, width), y=rng.uniform(0, height) if initial or not outdoors else -8,
                    speed=rng.uniform(24, 78), drift=rng.uniform(-9, 9),
                    radius=rng.uniform(.9, 2.7) if outdoors else rng.uniform(1.4, 2.5),
                    phase=rng.uniform(0, math.tau), frequency=rng.uniform(.35, 1.1),
                    brightness=rng.uniform(.4, .85), life=life,
                    age=rng.uniform(0, life) if initial else -rng.uniform(.2, 3.8),
                    vx=rng.uniform(-5, 5), vy=rng.uniform(-4, 4))

    def advance(self, width, height, outdoors, dt=0):
        width, height = max(1, width), max(1, height)
        count = min(140, max(14, round(width * height / 11000))) if outdoors else min(38, max(7, round(width * height / 34000)))
        if self.outdoors != outdoors:
            self.particles = []
            self.outdoors = outdoors
        old_w, old_h = self.size
        if old_w and old_h and self.size != (width, height):
            for particle in self.particles:
                particle['x'] *= width / old_w
                particle['y'] *= height / old_h
        self.size = width, height
        self.particles = self.particles[:count]
        while len(self.particles) < count:
            self.particles.append(self.spawn(width, height, outdoors, initial=True))
        dt = min(.1, max(0, dt))  # No jumps after a suspended/minimized window.
        self.time += dt
        for i, particle in enumerate(self.particles):
            if outdoors:
                particle['x'] = (particle['x'] + dt * (particle['drift'] + 11 * math.sin(
                    self.time * particle['frequency'] + particle['phase']))) % width
                particle['y'] += particle['speed'] * dt
                if particle['y'] > height + 8:
                    self.particles[i] = self.spawn(width, height, outdoors)
            else:
                particle['age'] += dt
                if particle['age'] >= particle['life']:
                    self.particles[i] = self.spawn(width, height, outdoors)
                elif particle['age'] >= 0:
                    particle['x'] = (particle['x'] + dt * (particle['vx'] + 3 * math.sin(
                        self.time * .7 + particle['phase']))) % width
                    particle['y'] = (particle['y'] + particle['vy'] * dt) % height

    @staticmethod
    def opacity(particle, outdoors):
        if outdoors:
            return particle['brightness']
        if particle['age'] < 0:
            return 0.0
        progress = min(1, particle['age'] / particle['life'])
        return math.sin(math.pi * progress) ** 1.5 * (.7 + particle['brightness'] * .3)
