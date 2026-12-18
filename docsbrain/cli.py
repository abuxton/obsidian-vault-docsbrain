"""docsbrain: fetch a docs source and (re)build an Obsidian brain from it.

    docsbrain sync              # fetch + build everything in config/brain.yaml
    docsbrain sync -p manual    # only some products (partial build)
    docsbrain fetch             # update the upstream cache only
    docsbrain build             # rebuild from the cache, no network
    docsbrain status            # show what would be imported
    docsbrain open              # explain how brain/ would be opened in Obsidian
    docsbrain open -y           # register brain/ with Obsidian and open it
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from .adapters import get_adapter
from .core.build import Builder
from .core.config import CONFIG_NAME, find_root, load_config
from .core.organise import Organiser, load_taxonomy
from .core.upstream import GitUpstream

log = logging.getLogger("docsbrain")


def _args(argv: list[str] | None) -> argparse.Namespace:
    root = find_root()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", type=Path, default=root / CONFIG_NAME, help="brain config (YAML)")
    common.add_argument("--cache", type=Path, default=root / ".cache", help="where to keep upstream data")
    common.add_argument("-o", "--out", type=Path, default=root / "brain", help="Obsidian vault folder")
    common.add_argument("-p", "--products", default="", help="comma-separated product slugs (default: all enabled)")
    common.add_argument("--offline", action="store_true", help="use the cached clone, do not fetch")
    common.add_argument("-v", "--verbose", action="store_true")

    ap = argparse.ArgumentParser(prog="docsbrain", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync", parents=[common], help="fetch upstream and build the brain")
    sub.add_parser("fetch", parents=[common], help="fetch upstream only")
    sub.add_parser("build", parents=[common], help="build the brain from the cached upstream")
    sub.add_parser("status", parents=[common], help="show products, latest versions and unknown upstream folders")
    op = sub.add_parser("open", help="open the brain in Obsidian (explains only; add -y to act)")
    op.add_argument("-y", "--yes", action="store_true", help="really register the vault in Obsidian and open it")
    op.add_argument("-o", "--out", type=Path, default=root / "brain", help="Obsidian vault folder")
    op.add_argument("--restart", action="store_true", help="quit a running Obsidian first (macOS)")
    op.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)-7s %(message)s")
    if args.cmd == "open":
        from .core.obsidian import explain, open_vault

        if not args.yes:
            print(explain(args.out, restart=args.restart))
            return 0
        return open_vault(args.out, restart=args.restart)

    config = load_config(args.config)
    only = {p.strip() for p in args.products.split(",") if p.strip()} or None
    if only:
        unknown = only - set(config.products)
        if unknown:
            log.error("Unknown product(s): %s. Known: %s", ", ".join(sorted(unknown)), ", ".join(sorted(config.products)))
            return 2
    offline = args.offline or args.cmd == "build"
    clone = (config.root / config.clone_dir) if config.clone_dir else args.cache / config.name / "upstream"
    up = GitUpstream(clone, config.repo, config.ref)
    up.ensure_clone(offline=offline)
    adapter = get_adapter(config.adapter)(config, up, args.cache / config.name, offline=offline)
    sources = adapter.resolve(config.enabled_products(only))

    if args.cmd == "status":
        print(f"upstream {config.repo} @ {up.commit()[:12]} ({up.commit_date()})")
        print("\n".join(adapter.status_lines(sources)))
        extra = adapter.unknown_sources()
        if extra:
            print(f"upstream folders not in {config.path.name}: " + ", ".join(extra))
        return 0

    started = time.time()
    up.checkout(adapter.sparse_patterns(sources))
    if args.cmd == "fetch":
        log.info("Upstream cache ready at %s (%s)", up.dir, up.commit()[:12])
        return 0
    for name in adapter.unknown_sources():
        log.debug("Upstream folder %s is not in %s", name, config.path.name)

    adapter.prepare(sources)
    pages = adapter.load(sources)
    adapter.finish(pages)
    organiser = Organiser(config, load_taxonomy(config.taxonomy_path))
    builder = Builder(config, args.out, organiser)
    builder.add_pages(pages)
    trees = adapter.nav(sources, builder.index)
    stats = builder.write(sources, trees, adapter.redirects(sources), up.commit(), up.commit_date(), adapter=adapter)
    removed = builder.cleanup({s.product for s in sources} if only else None)
    log.info("Wrote %d notes and %d navigation hubs (%d files touched, %d stale removed) in %.0fs",
             stats["notes"], stats["hubs"], len(builder.written), removed, time.time() - started)
    log.info("Links: %s", stats["links"])
    if builder.warnings:
        log.warning("%d warnings; see %s", len(builder.warnings), args.out / "_meta" / "build-report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
