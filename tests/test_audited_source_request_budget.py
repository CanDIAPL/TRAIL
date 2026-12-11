import base64
import hashlib
import unittest

from trail.autofill_fits_profiles import ASTROPHOT, KIDNAS, THREEDACS, recipe_files, verified_fits_metadata_paths
from trail.autofill_sources import GitHubSourceReader, SourceRevision


class AuditedSourceBudgetTests(unittest.TestCase):
    def fixture(self, revision, *, missing_required=False, tree_truncated=False):
        required = set(recipe_files(revision)) | set(verified_fits_metadata_paths(revision))
        names = sorted(required) + [f"project/public/source_{n:02d}.py" for n in range(64)]
        if missing_required:
            names.remove(sorted(required)[-1])
        tree = "b" * 40
        entries, blobs, requests = [], {}, []
        for name in names:
            raw = f"# source at {name}\n".encode()
            digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            entries.append({"path": name, "sha": digest, "type": "blob", "mode": "100644", "size": len(raw)})
            blobs[digest] = {"sha": digest, "encoding": "base64", "content": base64.b64encode(raw).decode()}
        def get(path, token):
            self.assertFalse(token)
            requests.append(path)
            if path == "/repos/" + revision.repository:
                return {"id": 1822, "full_name": revision.repository, "private": False}
            if "/git/commits/" in path:
                return {"sha": revision.commit, "tree": {"sha": tree}}
            if "/git/trees/" in path:
                return {"sha": tree, "tree": entries, "truncated": tree_truncated}
            if "/git/blobs/" in path:
                return blobs[path.rsplit("/", 1)[1]]
            raise AssertionError(path)
        return GitHubSourceReader(fetch=get), requests, required

    def test_pinned_complete_publication_keeps_evidence_and_limits_blob_reads(self):
        for source in (ASTROPHOT, THREEDACS, KIDNAS):
            with self.subTest(repo=source[0]):
                revision = SourceRevision(*source, "")
                reader, requests, required = self.fixture(revision)
                result = reader.read(revision, publication=True)
                self.assertLessEqual(sum("/git/blobs/" in path for path in requests), 18)
                self.assertTrue(required <= {f["path"] for f in result["files"]})
                self.assertEqual(result["filesRead"], 19)  # includes local repository metadata
                self.assertGreater(result["omittedFiles"], 0)

    def test_incomplete_or_truncated_audit_still_reads_general_publication_budget(self):
        revision = SourceRevision(*KIDNAS, "")
        for conditions in ({"missing_required": True}, {"tree_truncated": True}):
            with self.subTest(conditions=conditions):
                reader, requests, _ = self.fixture(revision, **conditions)
                result = reader.read(revision, publication=True)
                self.assertEqual(sum("/git/blobs/" in path for path in requests), 40)
                self.assertEqual(result["filesRead"], 41)

    def test_unrelated_revision_and_ports_only_are_unchanged(self):
        pinned = SourceRevision(*ASTROPHOT, "")
        reader, requests, _ = self.fixture(pinned)
        reader.read(pinned)
        self.assertEqual(sum("/git/blobs/" in path for path in requests), 24)
        unrelated = SourceRevision(pinned.repository, "c" * 40, "")
        reader, requests, _ = self.fixture(unrelated)
        reader.read(unrelated, publication=True)
        self.assertEqual(sum("/git/blobs/" in path for path in requests), 40)
