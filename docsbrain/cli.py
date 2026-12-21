"""docsbrain: fetch a docs source and (re)build an Obsidian brain from it.

    docsbrain sync              # fetch + build everything in config/brain.yaml
    docsbrain sync -p manual    # only some products (partial build)
    docsbrain fetch             # update the upstream cache only
    docsbrain build             # rebuild from the cache, no network
    docsbrain status            # show what would be imported
    docsbrain open              # explain how brain/ would be opened in Obsidian
    docsbrain open -y           # register brain/ with Obsidian and open it
    docsbrain plugins           # explain which community plugins the brain suggests
    docsbrain plugins -y        # install them into the vault

A brain whose config lists ``vaults:`` builds one Obsidian vault per entry into
``vaults/<folder>/``; ``--vault NAME`` limits a command to one of them.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from .adapters import VaultAdapter, get_adapter
from .core import images as product_images
from .core.build import Builder
from .core.config import CONFIG_NAME, BrainConfig, find_root, load_config
from .core.links import Target, obsidian_link
from .core.organise import Organiser, load_taxonomy
from .core.settings import write_vault_settings
from .core.upstream import GitUpstream

log = logging.getLogger("docsbrain")


def _args(argv: list[str] | None) -> argparse.Namespace:
    root = find_root()
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", type=Path, default=root / CONFIG_NAME, help="brain config (YAML)")
    common.add_argument("--cache", type=Path, default=root / ".cache", help="where to keep upstream data")
    common.add_argument("-o", "--out", type=Path, default=None, help="Obsidian vault folder (default: brain.out, else brain/)")
    common.add_argument("-p", "--products", default="", help="comma-separated product slugs (default: all enabled)")
    common.add_argument("--vault", default="", help="only this vault, when the config lists vaults (default: all)")
    common.add_argument("--vaults-dir", type=Path, default=root / "vaults", help="where vaults are built")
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
    op.add_argument("-o", "--out", type=Path, default=None, help="Obsidian vault folder (default: brain.out, else brain/)")
    op.add_argument("-c", "--config", type=Path, default=root / CONFIG_NAME, help="brain config (YAML)")
    op.add_argument("--vault", default="", help="which vault to open, when the config lists vaults")
    op.add_argument("--vaults-dir", type=Path, default=root / "vaults", help="where vaults are built")
    op.add_argument("--restart", action="store_true", help="quit a running Obsidian first (macOS)")
    op.add_argument("-v", "--verbose", action="store_true")
    pp = sub.add_parser("plugins", help="install the community plugins the brain suggests (explains only; add -y)")
    pp.add_argument("-y", "--yes", action="store_true", help="really download and enable the plugins in the vault")
    pp.add_argument("-o", "--out", type=Path, default=None, help="Obsidian vault folder (default: brain.out, else brain/)")
    pp.add_argument("-c", "--config", type=Path, default=root / CONFIG_NAME, help="brain config (YAML)")
    pp.add_argument("--vault", default="", help="which vault, when the config lists vaults (default: all)")
    pp.add_argument("--vaults-dir", type=Path, default=root / "vaults", help="where vaults are built")
    pp.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args(argv)


def _default_out(args: argparse.Namespace) -> Path:
    """--out, else ``brain.out`` from the config, else ``brain/`` in the brain repository."""
    if args.out is not None:
        return args.out
    if args.config.is_file():
        config = load_config(args.config)
        if config.out:
            return config.out
    return find_root() / "brain"


def main(argv: list[str] | None = None) -> int:
    args = _args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)-7s %(message)s")
    args.out = _default_out(args)
    if args.cmd == "open":
        from .core.obsidian import explain, open_vault

        out, cmd, sync, raw = args.out, "make open", "make sync", "uv run docsbrain open"
        if args.config.is_file():
            config = load_config(args.config)
            if config.hub and args.vault == "hub":
                out = args.vaults_dir / config.hub.folder
                cmd, sync, raw = "make open-hub", "make sync", "uv run docsbrain open --vault hub"
            elif config.vaults:
                if args.vault not in config.vaults:
                    log.error("Pick a vault to open: %s", ", ".join(f"--vault {v}" for v in config.vaults))
                    return 2
                out = args.vaults_dir / config.vaults[args.vault].folder
                cmd, sync = f"make open-{args.vault}", f"make sync VAULT={args.vault}"
                raw = f"uv run docsbrain open --vault {args.vault}"
        if not args.yes:
            print(explain(out, restart=args.restart, cmd=cmd, sync=sync, raw=raw))
            return 0
        others = []
        if args.config.is_file() and config.vaults:  # register every vault so cross-vault links work
            others = [args.vaults_dir / v.folder for v in config.vaults.values()]
            if config.hub:
                others.append(args.vaults_dir / config.hub.folder)
            others = [o for o in others if o != out]
        return open_vault(out, restart=args.restart, cmd=cmd, sync=sync, others=others)
    if args.cmd == "plugins":
        from .core.plugins import explain as explain_plugins
        from .core.plugins import install

        config = load_config(args.config)
        if not config.plugins:
            print(f"{config.path.name} suggests no community plugins (obsidian.plugins).")
            return 0
        hub_dir = args.vaults_dir / config.hub.folder if config.hub else None
        if config.vaults:
            ids = [args.vault] if args.vault else list(config.vaults)
            outs = [args.vaults_dir / config.vaults[v].folder for v in ids if v in config.vaults]
            if hub_dir and (not args.vault or args.vault == "hub"):
                outs = ([] if args.vault == "hub" else outs) + [hub_dir]
        else:
            outs = [args.out]
        targets = [(out, [p for p in config.plugins if not (p.hub_only and hub_dir and out != hub_dir)])
                   for out in outs]
        targets = [(out, plugins) for out, plugins in targets if plugins]
        if not args.yes:
            print("\n\n".join(explain_plugins(plugins, [out]) for out, plugins in targets))
            return 0
        return max((install(plugins, out) for out, plugins in targets), default=0)

    config = load_config(args.config)
    if args.vault and args.vault not in config.vaults:
        known = ", ".join(config.vaults) or "none; this config has no vaults"
        log.error("Unknown vault %s. Known: %s", args.vault, known)
        return 2
    only = {p.strip() for p in args.products.split(",") if p.strip()} or None
    if only:
        unknown = only - set(config.products)
        if unknown:
            log.error("Unknown product(s): %s. Known: %s", ", ".join(sorted(unknown)), ", ".join(sorted(config.products)))
            return 2
    offline = args.offline or args.cmd == "build"
    adapter_cls = get_adapter(config.adapter, config.adapter_module, config.adapter_path)
    if issubclass(adapter_cls, VaultAdapter):
        return _vault_adapter(args, config, adapter_cls, offline)
    if not config.repo or not config.site:
        log.error("%s needs upstream.repo and upstream.site for adapter %r", config.path.name, config.adapter)
        return 2
    clone = (config.root / config.clone_dir) if config.clone_dir else args.cache / config.name / "upstream"
    up = GitUpstream(clone, config.repo, config.ref)
    up.ensure_clone(offline=offline)
    adapter = adapter_cls(config, up, args.cache / config.name, offline=offline)
    vault_ids = ([args.vault] if args.vault else list(config.vaults)) if config.vaults else [None]
    # Building every vault: all products (and those vaults link to) are loaded together, so
    # references between them resolve to notes, to other vaults or to the site. Building one
    # vault (--vault) downloads only its own products and links; products of other vaults are
    # loaded too when an earlier full sync already downloaded them, so their links keep working.
    # Link-only products are never written.
    everything = config.vault_products() | {s for v in config.vaults.values() for s in v.links}
    load = set(config.vaults[args.vault].products) | set(config.vaults[args.vault].links) if args.vault else everything
    if only:
        load &= only
        everything &= only
    sources = adapter.resolve(config.enabled_products(everything))
    if args.vault and args.cmd != "status":
        present = {s.product for s in sources if s.root.is_dir() and any(s.root.iterdir())}
        extra = (present - load) & everything
        if extra:
            log.info("Also loading %d products of other vaults already downloaded, for links", len(extra))
        load |= extra
    sources = [s for s in sources if s.product in load]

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
    loaded = [s for s in sources if s.product in load]
    pages = adapter.load(loaded)
    adapter.finish(pages)
    redirects = adapter.redirects(loaded)
    taxonomy = load_taxonomy(config.taxonomy_path)
    image_warnings: list[str] = []
    images = product_images.collect(config, args.cache / config.name / "images", offline, image_warnings)
    for vault_id in vault_ids:
        if vault_id is None:
            out, vcfg, vsources = args.out, config, loaded
        else:
            vcfg = config.for_vault(vault_id)
            out = args.vaults_dir / vcfg.vault.folder
            vsources = [s for s in loaded if s.product in vcfg.products]
            if not vsources:
                continue
            log.info("Vault %s -> %s", vault_id, out)
        builder = Builder(vcfg, out, Organiser(vcfg, taxonomy, config))
        builder.add_pages([p for p in pages if p.product in vcfg.products])
        if vault_id is not None:
            builder.foreign = _foreign_targets(config, vault_id, pages, args.vaults_dir)
            _link_section(builder, config, vcfg, sources)
        vimages = {s: v for s, v in images.items() if s in vcfg.products}
        builder.images = {s: rel for s, (rel, _) in vimages.items()}
        builder.warnings += image_warnings
        trees = adapter.nav(vsources, builder.index)
        builder.written += product_images.write(out, vimages)
        stats = builder.write(vsources, trees, redirects, up.commit(), up.commit_date(), adapter=adapter)
        if config.template:
            _copy_template(config.template, out)
        removed = builder.cleanup({s.product for s in vsources} if only else None)
        log.info("Wrote %d notes and %d navigation hubs (%d files touched, %d stale removed) in %.0fs",
                 stats["notes"], stats["hubs"], len(builder.written), removed, time.time() - started)
        log.info("Links: %s", stats["links"])
        if builder.warnings:
            log.warning("%d warnings; see %s", len(builder.warnings), out / "_meta" / "build-report.md")
    if config.hub and not args.vault and not only:
        from .core.hub import write_hub

        hub_out = args.vaults_dir / config.hub.folder
        files = write_hub(config, hub_out, taxonomy, images)
        log.info("Hub vault -> %s (%d files)", hub_out, len(files))
    return 0


def _vault_adapter(args: argparse.Namespace, config: BrainConfig, cls: type[VaultAdapter], offline: bool) -> int:
    """sync / build / status / fetch for an adapter that writes the whole vault itself."""
    if config.vaults:
        log.error("vaults: is not supported with a vault adapter (%s); it writes one vault", cls.__name__)
        return 2
    adapter = cls(config, args.cache / config.name, offline=offline)
    if args.cmd == "status":
        print(f"{config.title}: adapter {cls.__module__}.{cls.__name__} -> {args.out}")
        print("\n".join(adapter.status_lines()))
        return 0
    if args.cmd == "fetch":
        log.info("Adapter %s reads its sources on build; nothing to fetch", cls.__name__)
        return 0
    started = time.time()
    args.out.mkdir(parents=True, exist_ok=True)
    stats = adapter.build(args.out, fetch=not offline) or {}
    groups = config.color_groups + adapter.color_groups(args.out)
    write_vault_settings(config.name, args.out, config.graph, groups, config.snippets)
    if config.template:
        _copy_template(config.template, args.out)
    for w in adapter.warnings:
        log.warning("%s", w)
    log.info("Built %s with %s in %.0fs: %s", args.out, cls.__name__, time.time() - started,
             ", ".join(f"{k} {v}" for k, v in stats.items()) or "done")
    return 0


def _copy_template(template: Path, out: Path) -> None:
    """Copy the brain's hand-written vault files (for example AGENTS.md and Obsidian settings).
    Guides are kept up to date; files under ``.obsidian/`` are only added when missing, so
    settings changed in Obsidian are kept."""
    if not template.is_dir():
        log.warning("Vault template %s not found", template)
        return
    for src in sorted(p for p in template.rglob("*") if p.is_file()):
        rel = src.relative_to(template)
        dest = out / rel
        if rel.parts[0] == ".obsidian" and dest.exists():
            continue
        if dest.exists() and dest.read_bytes() == src.read_bytes():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(src.read_bytes())


def _foreign_targets(config: BrainConfig, vault_id: str, pages, vaults_dir: Path) -> dict[str, Target]:
    """Pages that live only in other vaults, as link targets that open those vaults: from the
    pages loaded in this run, else from the other vault's last build (its _meta/index.jsonl)."""
    own = set(config.vaults[vault_id].products)
    home: dict[str, str] = {}
    for vid, v in config.vaults.items():
        if vid != vault_id:
            for slug in v.products:
                home.setdefault(slug, v.folder)
    out = {p.url: Target(p.note, p.doc.headings, vault=home[p.product])
           for p in pages if p.product not in own and p.product in home}
    loaded = {p.product for p in pages}
    for folder in dict.fromkeys(home.values()):
        index = vaults_dir / folder / "_meta" / "index.jsonl"
        if not index.is_file():
            continue
        for line in index.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            product = row.get("product")
            if product in own or product in loaded or home.get(product) != folder:
                continue
            path = urlsplit(row.get("url", "")).path.rstrip("/") or "/"
            out.setdefault(path, Target(row["note"].removesuffix(".md"), {}, vault=folder))
    return out


def _link_section(builder: Builder, config: BrainConfig, vcfg: BrainConfig, sources) -> None:
    """A Home section linking the docs of products this vault does not import."""
    by_product = {s.product: s for s in sources}
    lines = []
    for slug in vcfg.vault.links:
        s = by_product.get(slug)
        if s and s.url_base:
            lines.append(f"- [{config.products[slug].title}]({builder.full_url(s.url_base)})")
    if lines:
        builder.home_sections[vcfg.vault.links_heading] += lines
    others = [v for v in config.vaults.values() if v.id != vcfg.vault.id]
    if config.hub:
        builder.home_sections["Other vaults"].append(f"- [{config.hub.title}]({obsidian_link(config.hub.folder, 'Home')})")
    if others:
        builder.home_sections["Other vaults"] += [f"- [{v.title}]({obsidian_link(v.folder, 'Home')})" for v in others]


if __name__ == "__main__":
    sys.exit(main())
