"""Sprite selection and alert scheduling, independent of the window manager."""

import math

FRAME_MS = (
    (280, 110, 110, 140, 140, 320),
    (120,) * 7 + (220,),
    (120,) * 7 + (220,),
    (140, 140, 140, 280),
    (140, 140, 140, 140, 280),
    (140,) * 7 + (240,),
    (150,) * 5 + (260,),
    (120,) * 5 + (220,),
    (150,) * 5 + (280,),
)
IDLE, RIGHT, LEFT, WAVE, JUMP, FAIL, ASK, WORK, REVIEW = range(9)


def frame(row, elapsed_ms):
    seq = FRAME_MS[row]
    duration = sum(seq)
    hold = {IDLE: 2300, ASK: 1400, WORK: 250}.get(row, 0)
    elapsed_ms %= duration + hold
    for index, delay in enumerate(seq):
        if elapsed_ms < delay:
            return row, index
        elapsed_ms -= delay
    return row, 0


def gaze(dx, dy):
    if math.hypot(dx, dy) < 22:
        return 0, 6
    n = int(math.floor(math.atan2(dx, -dy) * 8 / math.pi + 0.5)) % 16
    return 9 + n // 8, n % 8


class Inbox:
    """Keep alert identity stable across polling, without writing decisions or chats."""

    def __init__(self):
        self.rows = ()
        self.current = None
        self.next_alert = {}
        self.mute_until = 0.0

    def update(self, notices, now, online=True):
        if not online:
            return False
        self.rows = tuple(notices)
        active = {n.key for n in self.rows}
        self.next_alert = {k: v for k, v in self.next_alert.items() if k in active}
        if self.current not in active:
            self.current = self.rows[0].key if self.rows else None
        if now < self.mute_until:
            return False
        pending = [n for n in self.rows if self.next_alert.get(n.key, 0) <= now]
        if not pending:
            return False
        self.current = pending[0].key
        for n in pending:
            self.next_alert[n.key] = math.inf
        return True

    def item(self):
        return next((n for n in self.rows if n.key == self.current), None)

    def cycle(self, delta=1):
        if self.rows:
            index = self.rows.index(self.item())
            self.current = self.rows[(index + delta) % len(self.rows)].key

    def snooze(self, now):
        if self.current:
            self.next_alert[self.current] = now + 600
            self.cycle()
        return any(self.next_alert.get(n.key) == math.inf for n in self.rows)
