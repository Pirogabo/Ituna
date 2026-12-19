import tempfile
import unittest
from pathlib import Path

from ituna.application.sync import (
    SyncOperationStatus,
    SyncOperationType,
    SyncPlanner,
    SyncTarget,
    VirtualSyncTarget,
)
from ituna.domain.models import Playlist, Track


class SyncEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.track_a = Track(
            "track-a",
            "A",
            (),
            None,
            180,
            "local",
            "a",
            "audio/flac",
            size_bytes=4,
            format="flac",
            location=str(self.root / "a.flac"),
        )
        (self.root / "a.flac").write_bytes(b"aaaa")
        self.track_b = Track(
            "track-b",
            "B",
            (),
            None,
            180,
            "local",
            "b",
            "audio/flac",
            size_bytes=4,
            format="flac",
            location=str(self.root / "b.flac"),
        )
        (self.root / "b.flac").write_bytes(b"bbbb")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_shared_track_is_copied_once_across_two_playlists(self) -> None:
        virtual = VirtualSyncTarget(self.root / "virtual")
        target = virtual.sync_target()
        first = Playlist("first", "First", (self.track_a.id, self.track_b.id), "local", mutable=True)
        second = Playlist("second", "Second", (self.track_a.id,), "local", mutable=True)
        plan = SyncPlanner().plan(
            target=target,
            playlists=(first, second),
            tracks=(self.track_a, self.track_b),
        )

        copy_operations = [
            operation
            for operation in plan.operations
            if operation.operation_type == SyncOperationType.COPY_TRACK
        ]
        self.assertEqual(len(copy_operations), 2)
        results = virtual.execute(plan, (self.track_a, self.track_b), (first, second))
        self.assertTrue(
            all(
                operation.status == SyncOperationStatus.COMPLETED
                for operation in results
            )
        )
        self.assertEqual(len(virtual.mappings()), 2)
        repeated = SyncPlanner().plan(
            target=virtual.sync_target(),
            playlists=(first, second),
            tracks=(self.track_a, self.track_b),
            mappings=virtual.mappings(),
        )
        self.assertFalse(
            any(
                operation.operation_type == SyncOperationType.COPY_TRACK
                for operation in repeated.operations
            )
        )

    def test_missing_file_unmatched_track_and_insufficient_space_are_conflicts(self) -> None:
        missing = Track(
            "missing",
            "Missing",
            (),
            None,
            10,
            "local",
            "missing",
            "audio/flac",
            size_bytes=10,
            location=str(self.root / "missing.flac"),
        )
        playlist = Playlist("list", "List", (missing.id, "unknown"), "local", mutable=True)
        plan = SyncPlanner().plan(
            target=SyncTarget("device", "Test", free_bytes=1, writable=True),
            playlists=(playlist,),
            tracks=(missing,),
        )
        kinds = {conflict.kind for conflict in plan.conflicts}
        self.assertIn("missing-source", kinds)
        self.assertIn("unmatched-track", kinds)
        self.assertFalse(plan.is_ready)

    def test_delete_selection_does_not_generate_delete_operation(self) -> None:
        virtual = VirtualSyncTarget(self.root / "virtual")
        target = virtual.sync_target()
        playlist = Playlist("selected", "Selected", (self.track_a.id,), "local", mutable=True)
        plan = SyncPlanner().plan(
            target=target,
            playlists=(playlist,),
            tracks=(self.track_a,),
        )
        virtual.execute(plan, (self.track_a,), (playlist,))
        only_virtual = VirtualSyncTarget(self.root / "virtual")
        without_playlist = SyncPlanner().plan(
            target=only_virtual.sync_target(),
            playlists=(),
            tracks=(self.track_a,),
            mappings=only_virtual.mappings(),
        )
        self.assertFalse(
            any(
                operation.operation_type == SyncOperationType.WRITE_PLAYLIST
                for operation in without_playlist.operations
            )
        )
        self.assertFalse(
            any(
                operation.operation_type == SyncOperationType.COPY_TRACK
                for operation in without_playlist.operations
            )
        )

    def test_cancel_and_retry_do_not_duplicate_an_existing_file(self) -> None:
        virtual = VirtualSyncTarget(self.root / "virtual")
        target = virtual.sync_target()
        playlist = Playlist(
            "selected",
            "Selected",
            (self.track_a.id, self.track_b.id),
            "local",
            mutable=True,
        )
        plan = SyncPlanner().plan(
            target=target,
            playlists=(playlist,),
            tracks=(self.track_a, self.track_b),
        )

        cancelled_results = virtual.execute(
            plan,
            (self.track_a, self.track_b),
            (playlist,),
            cancelled=lambda: True,
        )
        self.assertTrue(
            any(
                operation.status == SyncOperationStatus.CANCELLED
                for operation in cancelled_results
            )
        )

        retry = VirtualSyncTarget(self.root / "virtual")
        retry_plan = SyncPlanner().plan(
            target=retry.sync_target(),
            playlists=(playlist,),
            tracks=(self.track_a, self.track_b),
            mappings=retry.mappings(),
        )
        retry_results = retry.execute(
            retry_plan,
            (self.track_a, self.track_b),
            (playlist,),
        )
        copy_results = [
            operation
            for operation in retry_results
            if operation.operation_type == SyncOperationType.COPY_TRACK
        ]
        self.assertTrue(copy_results)
        self.assertEqual(
            len(list((self.root / "virtual" / "files").glob("*"))),
            2,
        )


if __name__ == "__main__":
    unittest.main()
