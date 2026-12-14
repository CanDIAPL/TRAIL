import base64
import hashlib
import unittest
from trail.autofill_fits_profiles import ASTROPHOT, KIDNAS, THREEDACS, recipe_files, verified_fits_metadata_paths, verified_fits_recipe
from trail.autofill_identity import identity_files
from trail.autofill_sources import GitHubSourceAccess, GitHubSourceReader, SourceRevision

class AuditTree:
    def __init__(self, revision, *, private=False, truncated=False, bad=None, late=False):
        self.revision = revision
        self.private = private
        self.truncated = truncated
        self.calls = []
        self.data = {}
        self.blobs = {}
        audited = set(recipe_files(revision)) | set(verified_fits_metadata_paths(revision))
        self.needed = audited
        for path in sorted(audited):
            self.data[path] = (f"{path} line\n" * 380).encode()
        if bad:
            self.data[bad] = b"\xffbad"
        self.data["docs/about.md"] = b"Identity evidence must not be lost.\n"
        self.data["LICENSE"] = b"fixture license\n"
        for i in range(22):
            self.data[f"{i:02}/Makefile" if late else f"src/example_{i}.py"] = f"print({i})\n".encode()
        self.tree=[]
        for path,raw in self.data.items():
            digest = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            self.blobs[digest] = (path,raw)
            self.tree.append({"type":"blob","mode":"100644","path":path,"size":len(raw),"sha":digest})

    def fetch(self,path,token):
        base="/repos/"+self.revision.repository
        assert path.startswith(base)
        assert token == ("test-access" if self.private else "")
        suffix=path.removeprefix(base)
        if not suffix:
            return {"id":781,"full_name":self.revision.repository,"private":self.private,"name":"Repository"}
        if suffix.startswith("/git/commits/"):
            return {"sha":self.revision.commit,"tree":{"sha":"c"*40}}
        if suffix.startswith("/git/trees/"):
            return {"sha":"c"*40,"truncated":self.truncated,"tree":self.tree}
        if suffix.startswith("/git/blobs/"):
            digest=suffix.rsplit("/",1)[-1]
            name,raw=self.blobs[digest]
            self.calls.append(name)
            return {"sha":digest,"encoding":"base64","content":base64.b64encode(raw).decode()}
        raise AssertionError("Unexpected repository path")

class AuditedPublicationSourceSelectionTests(unittest.TestCase):
    def test_audited_public_reads_only_exact_recipe_and_small_identity_documents(self):
        for repo,commit in (ASTROPHOT,THREEDACS,KIDNAS):
            with self.subTest(repo=repo):
                revision=SourceRevision(repo,commit)
                f=AuditTree(revision)
                source=GitHubSourceReader(fetch=f.fetch).read(revision,publication=True)
                self.assertEqual(set(f.calls),f.needed|{"docs/about.md"})
                self.assertGreater(source["omittedFiles"],0)
                self.assertIsNotNone(verified_fits_recipe(source,revision))
                self.assertIn("docs/about.md",[x["path"] for x in identity_files(source["files"])])

    def test_legacy_selection_remains_for_uncertain_or_unaudited_context(self):
        for change in ("private","late","bad","truncated","revision"):
            with self.subTest(change=change):
                repo,commit=THREEDACS
                rev=SourceRevision(repo,commit if change!="revision" else "e"*40)
                kwargs={change:True} if change in {"private","late","truncated"} else {}
                if change=="bad": kwargs["bad"]=recipe_files(rev)[0]
                f=AuditTree(rev,**kwargs)
                access=GitHubSourceAccess(781,"test-access") if change=="private" else None
                source=GitHubSourceReader(access=access,fetch=f.fetch).read(rev,publication=True)
                self.assertIn("LICENSE",f.calls)
                self.assertEqual(len(f.calls),len(set(f.calls)))
                self.assertEqual(source["private"],change=="private")
                if change in {"bad","revision"}:
                    self.assertIsNone(verified_fits_recipe(source,rev))
