"""Choose ordinary visual providers from bounded, real-request history."""
from __future__ import annotations

from collections import defaultdict, deque
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit


class VisionRouting:
    WINDOW_SECONDS = 7 * 86400
    REFRESH_SECONDS = 60
    PROBE_SECONDS = 1800
    MIN_SAMPLES = 10
    MAX_SAMPLES = 40
    MAX_HISTORY_BYTES = 4 * 1024 * 1024

    def __init__(self, event_path: Path):
        self.event_path = Path(event_path)
        self._refresh_at = 0.0
        self._history = {}

    @staticmethod
    def _key(provider):
        return (urlsplit(provider.get('base_url', '')).hostname or '', provider.get('model', ''))

    def _recent(self, now):
        if now < self._refresh_at:
            return self._history
        history = defaultdict(lambda: deque(maxlen=self.MAX_SAMPLES))
        try:
            with self.event_path.open('rb') as handle:
                handle.seek(0, 2)
                offset = max(0, handle.tell() - self.MAX_HISTORY_BYTES)
                handle.seek(offset)
                if offset:
                    handle.readline()
                lines = handle.read().decode('utf-8', errors='replace').splitlines()
            for line in lines:
                try:
                    event = json.loads(line)
                    stamp = float(event.get('time', 0))
                    if (event.get('kind') != 'vision' or event.get('purpose', '') not in ('', 'vision')
                            or event.get('status') not in ('success', 'error')
                            or not 0 <= now - stamp <= self.WINDOW_SECONDS):
                        continue
                    key = (event.get('provider', ''), event.get('model', ''))
                    history[key].append((stamp, event['status'] == 'success'))
                except (ValueError, TypeError, AttributeError):
                    continue
        except OSError:
            pass
        self._history = dict(history)
        self._refresh_at = now + self.REFRESH_SECONDS
        return self._history

    def _interval(self, rows):
        # Require two full windows of evidence before extending recovery.
        if len(rows) < 2 * self.MIN_SAMPLES:
            return self.PROBE_SECONDS
        recent = sorted(rows, key=lambda r: r[0])[-20:]
        if sum(ok for _, ok in recent) <= 5 or not any(ok for _, ok in recent[-8:]):
            return 4 * 3600
        if sum(ok for _, ok in recent) < 10:
            return 3600
        return self.PROBE_SECONDS

    def _claim_probe(self, provider, now, interval):
        # A new decision starts a quiet interval. Subsequent processes share the
        # same claim, so restarting workers cannot cause repeated recovery calls.
        key = hashlib.sha256(json.dumps(self._key(provider)).encode()).hexdigest()
        path = self.event_path.with_name(self.event_path.stem + '.vision-probes.sqlite3')
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path, timeout=0.1)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS probes (provider TEXT PRIMARY KEY, attempted_at REAL NOT NULL)')
                created = db.execute('INSERT OR IGNORE INTO probes VALUES (?,?)', (key, now))
                if created.rowcount:
                    return False
                claimed = db.execute('UPDATE probes SET attempted_at=? WHERE provider=? AND attempted_at<=?',
                                     (now, key, now - interval))
                return bool(claimed.rowcount)
        except (OSError, sqlite3.Error):
            return False

    def order(self, providers, *, now=None):
        providers = list(providers)
        if len(providers) < 2:
            return providers
        now = time.time() if now is None else now
        history = self._recent(now)
        rates = {}
        interval = self.PROBE_SECONDS
        for index, provider in enumerate(providers):
            rows = history.get(self._key(provider), ())
            # Cached samples expire even within the short read-cache interval.
            rows = [row for row in rows if 0 <= now - row[0] <= self.WINDOW_SECONDS]
            if len(rows) >= self.MIN_SAMPLES:
                if index == 0:
                    interval = self._interval(rows)
                rates[index] = sum(success for _, success in rows) / len(rows)
        best = max(rates, key=rates.get, default=0)
        if (best == 0 or 0 not in rates or rates[best] < 0.8
                or rates[best] - rates[0] < 0.2):
            return providers
        ordered = [providers[best]] + providers[:best] + providers[best + 1:]
        if self._claim_probe(providers[0], now, interval):
            return providers
        return ordered
