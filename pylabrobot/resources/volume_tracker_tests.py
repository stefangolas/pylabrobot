import unittest

from pylabrobot.resources.errors import (
  TooLittleLiquidError,
  TooLittleVolumeError,
)
from pylabrobot.resources.volume_tracker import VolumeTracker


class TestVolumeTracker(unittest.TestCase):
  """Test for the tip volume tracker"""

  def test_init(self):
    tracker = VolumeTracker(thing="test", max_volume=100)
    self.assertEqual(tracker.get_free_volume(), 100)
    self.assertEqual(tracker.get_used_volume(), 0)

    tracker.set_volume(20)
    self.assertEqual(tracker.get_free_volume(), 80)
    self.assertEqual(tracker.get_used_volume(), 20)

  def test_validation_preserves_pending_volume_and_callbacks(self):
    """Read-only checks use the pending volume without changing or notifying it."""
    tracker = VolumeTracker(thing="test", max_volume=100, initial_volume=60)
    tracker.remove_liquid(20)
    calls = []
    tracker.register_callback(lambda: calls.append(tracker.get_used_volume()))
    tracker.validate_remove_liquid(40)
    tracker.validate_add_liquid(60)
    with self.assertRaises(TooLittleLiquidError):
      tracker.validate_remove_liquid(41)
    with self.assertRaises(TooLittleVolumeError):
      tracker.validate_add_liquid(61)
    self.assertEqual(tracker.volume, 60)
    self.assertEqual(tracker.get_used_volume(), 40)
    self.assertEqual(calls, [])

  def test_add_liquid(self):
    tracker = VolumeTracker(thing="test", max_volume=100)

    tracker.add_liquid(volume=20)
    self.assertEqual(tracker.get_used_volume(), 20)
    self.assertEqual(tracker.get_free_volume(), 80)

    tracker.commit()
    self.assertEqual(tracker.get_used_volume(), 20)
    self.assertEqual(tracker.get_free_volume(), 80)

    with self.assertRaises(TooLittleVolumeError):
      tracker.add_liquid(volume=100)

  def test_remove_liquid(self):
    tracker = VolumeTracker(thing="test", max_volume=100, initial_volume=60)
    tracker.commit()

    self.assertEqual(tracker.get_used_volume(), 60)
    tracker.remove_liquid(volume=20)
    tracker.commit()
    self.assertEqual(tracker.get_used_volume(), 40)

    with self.assertRaises(TooLittleLiquidError):
      tracker.remove_liquid(volume=100)

  def test_a_callback_registered_twice_is_called_once(self):
    """A tip that enters the same spot again registers the spot's callback again."""
    tracker = VolumeTracker(thing="test", max_volume=100)
    calls: list = []
    callback = lambda: calls.append(1)  # noqa: E731
    tracker.register_callback(callback)
    tracker.register_callback(callback)
    tracker.set_volume(10)
    self.assertEqual(calls, [1])

  def test_a_rollback_tells_the_callbacks(self):
    """A failed operation is rolled back, and a listener is told the volume it last saw is gone."""
    tracker = VolumeTracker(thing="test", max_volume=100, initial_volume=60)
    seen: list = []
    tracker.register_callback(lambda: seen.append(tracker.pending_volume))
    tracker.remove_liquid(volume=20)
    tracker.rollback()
    self.assertEqual(seen, [40, 60])


class TestComposition(unittest.TestCase):
  """Well-mixed composition: empty means not known, otherwise it sums to the volume."""

  def test_set_composition_is_absolute_and_sets_the_volume(self):
    t = VolumeTracker(thing="w", max_volume=100, initial_volume=10)
    t.set_composition({"buffer": 30, "enzyme": 10})
    self.assertEqual(t.get_used_volume(), 40)
    self.assertEqual(t.get_composition(), {"buffer": 30, "enzyme": 10})
    t.set_composition({"buffer": 5})
    self.assertEqual((t.get_used_volume(), t.get_composition()), (5, {"buffer": 5}))

  def test_removal_takes_every_liquid_in_proportion(self):
    t = VolumeTracker(thing="w", max_volume=100)
    t.set_composition({"buffer": 30, "enzyme": 10})
    t.remove_liquid(20)
    self.assertAlmostEqual(t.get_composition()["buffer"], 15)
    self.assertAlmostEqual(t.get_composition()["enzyme"], 5)

  def test_a_named_addition_keeps_it_known_an_unnamed_one_does_not(self):
    t = VolumeTracker(thing="w", max_volume=100)
    t.add_liquid(10, liquid="buffer")
    t.add_liquid(5, liquid="enzyme")
    self.assertEqual(t.get_composition(), {"buffer": 10, "enzyme": 5})
    t.add_liquid(5)
    self.assertEqual((t.get_used_volume(), t.get_composition()), (20, {}))
    t.add_liquid(5, liquid="buffer")  # once unknown, it stays unknown until set
    self.assertEqual(t.get_composition(), {})

  def test_volume_without_names_is_not_a_known_composition(self):
    t = VolumeTracker(thing="w", max_volume=100, initial_volume=10)
    t.add_liquid(5, liquid="buffer")
    self.assertEqual(t.get_composition(), {})

  def test_rollback_commit_and_serialization_carry_it(self):
    t = VolumeTracker(thing="w", max_volume=100)
    t.set_composition({"buffer": 40})
    t.add_liquid(10, liquid="enzyme")
    t.rollback()
    self.assertEqual(t.get_composition(), {"buffer": 40})
    t.add_liquid(10, liquid="enzyme")
    t.commit()
    u = VolumeTracker(thing="x", max_volume=1)
    u.load_state(t.serialize())
    self.assertEqual(u.get_composition(), {"buffer": 40, "enzyme": 10})
    u.load_state({"volume": 3, "pending_volume": 3, "thing": "w", "max_volume": 100})  # older state
    self.assertEqual(u.get_composition(), {})

  def test_set_volume_scales_a_known_composition(self):
    t = VolumeTracker(thing="w", max_volume=100)
    t.set_composition({"buffer": 30, "enzyme": 10})
    t.set_volume(20)
    self.assertEqual(t.get_composition(), {"buffer": 15, "enzyme": 5})

  def test_get_liquids_reads_the_composition(self):
    from pylabrobot.resources.liquid import Liquid
    t = VolumeTracker(thing="w", max_volume=100)
    with self.assertWarns(DeprecationWarning):
      t.set_liquids([(Liquid.WATER, 30), (Liquid.DMSO, 10)])
    self.assertEqual(t.get_composition(), {"WATER": 30, "DMSO": 10})
    with self.assertWarns(DeprecationWarning):
      self.assertEqual(t.get_liquids(4), [("WATER", 3), ("DMSO", 1)])
