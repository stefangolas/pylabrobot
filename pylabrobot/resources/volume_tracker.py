import contextlib
import sys
import warnings
from typing import Callable, Dict, List, Optional, Tuple, Union

from pylabrobot.resources.errors import (
  TooLittleLiquidError,
  TooLittleVolumeError,
)
from pylabrobot.resources.liquid import Liquid
from pylabrobot.serializer import SerializableMixin

this = sys.modules[__name__]
this.volume_tracking_enabled = False  # type: ignore


def set_volume_tracking(enabled: bool):
  this.volume_tracking_enabled = enabled  # type: ignore


def does_volume_tracking() -> bool:
  return this.volume_tracking_enabled  # type: ignore


@contextlib.contextmanager
def no_volume_tracking():
  old_value = this.volume_tracking_enabled
  this.volume_tracking_enabled = False  # type: ignore
  try:
    yield
  finally:
    this.volume_tracking_enabled = old_value  # type: ignore


VolumeTrackerCallback = Callable[[], None]


Composition = Dict[str, float]


def _name(liquid: Union[None, str, Liquid]) -> Optional[str]:
  return liquid.name if isinstance(liquid, Liquid) else liquid


def _scaled(parts: Composition, total: float) -> Composition:
  have = sum(parts.values())
  return {k: v * total / have for k, v in parts.items()} if have > 0 and total > 0 else {}


class VolumeTracker(SerializableMixin):
  """A volume tracker tracks operations that change the volume in a container and raises errors
  if the volume operations are invalid.

  Composition (this fork, after upstream dropped per-liquid tracking in #744): the liquid is taken
  as well mixed, `{name: uL}`. It is either empty, meaning not known, or sums to the volume. A
  removal takes every liquid in proportion; an addition names its liquid, and an unnamed addition
  to a known composition makes it unknown rather than guessing. `set_composition` is absolute.
  """

  def __init__(
    self,
    thing: str,
    max_volume: float,
    initial_volume: Optional[float] = None,
  ) -> None:
    self._is_disabled = False
    self.thing = thing
    self.max_volume = max_volume
    self.volume = initial_volume or 0
    self.pending_volume = initial_volume or 0
    self.composition: Composition = {}
    self.pending_composition: Composition = {}

    # Everyone who wants to hear of a change: the thing tracked, and the spot a tip rests in.
    self._callbacks: List[VolumeTrackerCallback] = []

  @property
  def is_disabled(self) -> bool:
    return self._is_disabled

  def disable(self) -> None:
    """Disable the volume tracker."""
    self._is_disabled = True

  def enable(self) -> None:
    """Enable the volume tracker."""
    self._is_disabled = False

  def set_volume(self, volume: float) -> None:
    """Set the volume in the container. A known composition is kept in proportion."""
    self.volume = volume
    self.pending_volume = volume
    self.composition = self.pending_composition = _scaled(self.pending_composition, volume)

    for callback in self._callbacks:
      callback()

  def set_composition(self, parts: Composition) -> None:
    """Set what the container holds, `{name: uL}`; the volume becomes their sum."""
    parts = {str(_name(k)): float(v) for k, v in parts.items() if v > 0}
    self.volume = self.pending_volume = sum(parts.values())
    self.composition, self.pending_composition = parts, dict(parts)

    for callback in self._callbacks:
      callback()

  def set_liquids(self, liquids: List[Tuple[Optional["Liquid"], float]]) -> None:
    """Set the liquids in the container.

    Deprecated:
    Use `set_composition` (named liquids) or `set_volume` instead.
    """
    warnings.warn(
      "`set_liquids` is deprecated and will be removed in a future version. "
      "Use `set_composition` or `set_volume` instead.",
      DeprecationWarning,
      stacklevel=2,
    )
    if liquids and all(liquid is not None for liquid, _ in liquids):
      parts: Composition = {}
      for liquid, volume in liquids:
        parts[str(_name(liquid))] = parts.get(str(_name(liquid)), 0.0) + volume
      self.set_composition(parts)
    else:
      self.pending_composition = self.composition = {}
      self.set_volume(sum(volume for _, volume in liquids))

  def get_composition(self) -> Composition:
    """What the container holds, `{name: uL}`, pending operations included; empty if not known."""
    return dict(self.pending_composition)

  def get_used_volume(self) -> float:
    """Get the used volume of the container. Note that this includes pending operations."""
    return self.pending_volume

  def get_free_volume(self) -> float:
    """Get the free volume of the container. Note that this includes pending operations."""
    return self.max_volume - self.get_used_volume()

  def validate_remove_liquid(self, volume: float) -> None:
    """Check available liquid without changing volumes or notifying callbacks."""
    if (volume - self.get_used_volume()) > 1e-6:
      raise TooLittleLiquidError(
        f"Not enough liquid in container: {volume}uL > {self.get_used_volume()}uL."
      )

  def remove_liquid(self, volume: float) -> None:
    """Remove liquid from the container."""
    self.validate_remove_liquid(volume)
    self.pending_volume -= volume
    self.pending_composition = _scaled(self.pending_composition, self.pending_volume)

    for callback in self._callbacks:
      callback()

  def validate_add_liquid(self, volume: float) -> None:
    """Check available capacity without changing volumes or notifying callbacks."""
    if (volume - self.get_free_volume()) > 1e-6:
      raise TooLittleVolumeError(
        f"Not enough space in container: {volume}uL > {self.get_free_volume()}uL."
      )

  def add_liquid(self, volume: float, liquid: Union[None, str, Liquid] = None) -> None:
    """Add liquid to the container; `liquid` names it (needed to keep the composition known)."""
    self.validate_add_liquid(volume)
    known = bool(self.pending_composition) or self.pending_volume <= 1e-9
    self.pending_volume += volume
    if liquid is not None and known:
      name = str(_name(liquid))
      self.pending_composition[name] = self.pending_composition.get(name, 0.0) + volume
    else:
      self.pending_composition = {}

    for callback in self._callbacks:
      callback()

  def get_liquids(self, top_volume: float) -> List[Tuple[Optional[Liquid], float]]:
    """Get the liquids in the top `top_volume` uL.

    Deprecated: use `get_composition`. Well mixed, so the top holds every liquid in proportion;
    `(None, top_volume)` when the composition is not known.
    """
    warnings.warn(
      "`get_liquids` is deprecated and will be removed in a future version. "
      "Use `get_composition` instead.",
      DeprecationWarning,
      stacklevel=2,
    )
    if (top_volume - self.get_used_volume()) > 1e-6:
      raise TooLittleLiquidError(f"Tracker only has {self.get_used_volume()}uL")
    parts = _scaled(self.pending_composition, top_volume)
    return list(parts.items()) if parts else [(None, top_volume)]  # type: ignore[list-item]

  def commit(self) -> None:
    """Commit the pending operations."""
    if self.is_disabled:
      raise RuntimeError(f"Volume tracker {self.thing} is disabled. Call `enable()`.")
    self.volume = self.pending_volume
    self.composition = dict(self.pending_composition)

    for callback in self._callbacks:
      callback()

  def rollback(self) -> None:
    """Rollback the pending operations."""
    if self.is_disabled:
      raise RuntimeError("Volume tracker is disabled. Call `enable()`.")
    self.pending_volume = self.volume
    self.pending_composition = dict(self.composition)

    for callback in self._callbacks:
      callback()

  def serialize(self) -> dict:
    """Serialize the volume tracker."""
    return {
      "volume": self.volume,
      "pending_volume": self.pending_volume,
      "thing": self.thing,
      "max_volume": self.max_volume,
      "composition": dict(self.composition),
      "pending_composition": dict(self.pending_composition),
    }

  def load_state(self, state: dict) -> None:
    """Load the state of the volume tracker."""
    self.volume = state["volume"]
    self.pending_volume = state["pending_volume"]
    self.thing = state["thing"]
    self.max_volume = state["max_volume"]
    self.composition = dict(state.get("composition", {}))
    self.pending_composition = dict(state.get("pending_composition", self.composition))

  def register_callback(self, callback: VolumeTrackerCallback) -> None:
    """Call `callback` on every change; one already registered is not added again."""
    if callback not in self._callbacks:
      self._callbacks.append(callback)
