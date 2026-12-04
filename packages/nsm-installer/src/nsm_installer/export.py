"""`nsm-export`: a mod's public code repo (DESIGN #18): what its zip ships plus what builds it, its notes stripped as the
package strips them, into a folder that is (or becomes) a checkout of the public repo. Moved from Resident Evil REmix's
tools/release/export.py (REmix main c41255ff); what goes in is the product file's `package` section.

    nsm-export <folder> [--product nsm-product.json]      # replace everything in <folder> but its .git
    nsm-export <folder> --list                            # only list what would go in

What goes in: nsm-package's choice of files (package.files less inHouse, dev packs' own files and unused onlyUsed
scripts), the product file itself, `package.export.files` (what builds the package: sources of built helpers, notices,
tool getters) and the public repo's own top-level files from `package.export.public` (README, workflow, issue form),
copied as they are. Never an in-house file: those are checked again on the written export.

Our files are stripped by strip.py (comments, docstrings, note cells, private names; line numbers kept), except
`keepComments` files, which lose only asides naming people or the private notes, line by line. Then the export is
scanned for private words, user folders and pointers to in-house notes (the authors' names may stand: the public
credits them), and for files GitHub would refuse. Any hit stops the export with nothing left half-written to commit.
Committing and pushing is done by hand in <folder>, one commit per export (the public repo's history is its own).
"""
import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from nsm_installer import files as F, packager, product as products, strip
from nsm_installer.errors import InstallError

TOO_BIG = 50 << 20      # GitHub refuses files over 100 MB and warns over 50


def sources(product, pkg):
    """({repo-relative posix path: source file} of everything the export takes from the repo, the public files, the
    build files). A build file may be one the package leaves out (a helper's C source): that is what it is for."""
    root = product.root
    shipped, _, _ = packager.select(product, pkg)
    out = {rel: root / rel for rel in shipped}
    out["nsm-product.json"] = root / "nsm-product.json"
    ex = pkg["export"]
    build = packager.listed(root, {"files": ex.get("files", [])}) if ex.get("files") else []
    build = {rel for rel in build if rel != pkg["privateWords"]}
    out.update((rel, root / rel) for rel in build)
    public = {}
    if ex.get("public"):
        base = root / ex["public"]
        public = {rel: base / rel for rel in F.walk(base, base)}
        for rel in list(out):
            if rel == ex["public"] or rel.startswith(ex["public"].rstrip("/") + "/"):
                del out[rel]
    out.update(public)
    return out, set(public), build


def clear(dest):
    """Everything in dest but its .git."""
    for p in dest.iterdir():
        if p.name == ".git":
            continue
        shutil.rmtree(p) if p.is_dir() else p.unlink()


def check(dest, pkg, public, private, build=()):
    """Problems with the written export: [text]."""
    bad = []
    rels = [f.relative_to(dest).as_posix() for f in sorted(dest.rglob("*"))
            if f.is_file() and ".git" not in f.relative_to(dest).parts]
    for rel in rels:
        if rel not in public and rel not in build and packager.in_house(rel, pkg):
            bad.append(f"in-house file: {rel}")
        if (dest / rel).stat().st_size > TOO_BIG:
            bad.append(f"over {TOO_BIG >> 20} MB: {rel}")
    scan = [rel for rel in rels if rel != "nsm-product.json"]
    bad += [f"{rel}:{n}: {line}" for rel, n, line in strip.find_leaks(dest, scan, private, allow_people=True)]
    # the product file as it is, but its package section names the in-house patterns and the private words file
    if (dest / "nsm-product.json").is_file():
        doc = json.loads((dest / "nsm-product.json").read_text(encoding="utf-8"))
        doc.pop("package", None)
        bad += [f"nsm-product.json: {line}" for line in json.dumps(doc, indent=1, ensure_ascii=False).splitlines()
                if private.leaky(line, allow_people=True)]
    ours = [dest / rel for rel in rels if any(F.matches(p, rel) for p in pkg["binaries"])]
    bad += [f"user folder path in {Path(f).relative_to(dest).as_posix()}" for f in strip.find_binary_leaks(ours)]
    return bad


def export(product_file, folder, out=print):
    product = products.load(product_file)
    root, pkg = product.root, packager.settings(product)
    private = strip.Private.load(root / pkg["privateWords"] if pkg["privateWords"] else None)
    files, public, build = sources(product, pkg)
    dest = Path(folder).resolve()
    if dest == root.resolve() or root.resolve() in dest.parents:
        packager.stop("export into a folder outside the mod's repo")
    dest.mkdir(parents=True, exist_ok=True)
    clear(dest)
    try:
        for rel, src in files.items():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
        keep = pkg["export"].get("keepComments", [])
        kinds = {}
        for rel in files:
            if rel in public or rel == "nsm-product.json" or any(F.matches(p, rel) for p in pkg["keepNotes"]):
                continue
            if any(F.matches(p, rel) for p in keep):
                f = dest / rel
                lines = f.read_text(encoding="utf-8").split("\n")
                f.write_text("\n".join(private.scrub(line) for line in lines), encoding="utf-8", newline="")
                continue
            if kind := strip.strip_file(dest / rel, rel, private):
                kinds[kind] = kinds.get(kind, 0) + 1
        out(f"our notes stripped: {kinds}")
        if bad := check(dest, pkg, public, private, build):
            packager.stop("export stopped, nothing left to commit:\n" + "\n".join(f"  {b}" for b in bad[:40]))
    except BaseException:
        clear(dest)
        raise
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file() and ".git" not in f.relative_to(dest).parts)
    out(f"{dest}: {len(files)} files, {size >> 20} MB, clean")
    return dest


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="nsm-export", description=__doc__.split("\n")[0])
    ap.add_argument("folder", type=Path, help="an empty folder or a checkout of the public repo")
    ap.add_argument("--product", default=os.environ.get("NSM_PRODUCT") or "nsm-product.json")
    ap.add_argument("--list", action="store_true", help="only list what would go in")
    a = ap.parse_args(argv)
    try:
        if a.list:
            product = products.load(a.product)
            files, _, _ = sources(product, packager.settings(product))
            print("\n".join(sorted(files)))
            print(f"{len(files)} files")
            return 0
        export(a.product, a.folder)
    except (packager.PackageError, InstallError, strip.StripError) as e:
        print(f"nsm-export: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
