"""Client bookkeeping, kept apart from router polling (no Home Assistant imports)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final

from .models import RouterClient
from .summaries import is_home, merge_client_names, update_last_active

DEFAULT_CONSIDER_HOME_TIME: Final = timedelta(seconds=180)
# Upper bound for remembered clients; phones with random MAC addresses would
# otherwise add a new entry every time they rejoin.
MAX_REMEMBERED_CLIENTS: Final = 512


@dataclass(slots=True)
class ClientTracker:
    """What the integration remembers about the router's clients.

    The router list itself is bounded by the router; what is kept here beyond
    it is pruned on every update (see ``_prune``), so it cannot grow without
    limit.
    """

    track_unknown: bool = True
    consider_home: timedelta = DEFAULT_CONSIDER_HOME_TIME
    # MACs that already have entities, per platform; forgotten on device removal.
    tracked_macs: set[str] = field(default_factory=set)
    sensor_macs: set[str] = field(default_factory=set)
    # Last known name per MAC; kept when the router sends no name.
    names: dict[str, str] = field(default_factory=dict)
    # Last time each MAC was seen connected, for consider_home.
    last_active: dict[str, datetime] = field(default_factory=dict)

    def update(self, clients: Mapping[str, RouterClient], now: datetime) -> set[str]:
        """Take in one router list; returns the MACs whose name changed."""
        self.names, changed = merge_client_names(self.names, clients)
        self.last_active = update_last_active(self.last_active, clients, now)
        self._prune(clients, now)
        return changed & self.names.keys()

    def wants(self, mac: str, client: RouterClient) -> bool:
        """Whether a new client gets entities (unnamed ones only if tracked)."""
        return self.track_unknown or bool(client.name or self.names.get(mac))

    def is_home(self, mac: str, client: RouterClient | None, now: datetime) -> bool:
        """Connected now, or within the consider-home time."""
        return is_home(
            client is not None and client.connected,
            self.last_active.get(mac),
            now,
            self.consider_home,
        )

    def forget(self, macs: Iterable[str]) -> None:
        """Drop everything about removed devices."""
        for mac in macs:
            self.tracked_macs.discard(mac)
            self.sensor_macs.discard(mac)
            self.names.pop(mac, None)
            self.last_active.pop(mac, None)

    def _prune(self, clients: Mapping[str, RouterClient], now: datetime) -> None:
        """Keep only clients the router lists or that have entities."""
        keep = clients.keys() | self.tracked_macs | self.sensor_macs
        self.names = {mac: name for mac, name in self.names.items() if mac in keep}
        self.last_active = {
            mac: seen
            for mac, seen in self.last_active.items()
            if mac in keep or now - seen < self.consider_home
        }
        for store in (self.names, self.last_active):
            if len(store) > MAX_REMEMBERED_CLIENTS:
                # Oldest activity first; MACs never seen active go first.
                ranked = sorted(
                    store,
                    key=lambda mac: self.last_active.get(
                        mac, datetime.min.replace(tzinfo=now.tzinfo)
                    ),
                )
                for mac in ranked[: len(store) - MAX_REMEMBERED_CLIENTS]:
                    store.pop(mac, None)
