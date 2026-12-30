"""Provider-aware C13 adapter without altering the established ScreenScraper receipt policy."""
import importlib.util
from pathlib import Path

PROVIDERS = frozenset({"screenscraper", "thegamesdb", "mobygames", "igdb", "openretro"})


def prepare(cache, rom_root, platform, output, *, provider, gameplay_verified=False):
    if provider not in PROVIDERS:
        raise ValueError("Unsupported editorial provider")
    # Load a private instance of the original normalization and media validator.
    # Its historical source pin and receipt policy remain unchanged.
    path = Path(__file__).with_name("prepare-skyscraper-editorial.py")
    spec = importlib.util.spec_from_file_location("_gamingcloud_provider_adapter", path)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    read_xml = adapter.read_xml

    def provider_xml(path, expected):
        root = read_xml(path, expected)
        if expected == "resources":
            # The pinned adapter accepts a single source. Normalize only the
            # selected source in-memory; never modify the original cache.
            for row in list(root):
                if row.tag != "resource" or list(row):
                    raise ValueError("Unexpected provider cache resource")
                if row.get("source") != provider:
                    root.remove(row)
                else:
                    row.set("source", "screenscraper")
        return root

    adapter.read_xml = provider_xml
    result = adapter.prepare(cache, rom_root, platform, output,
                             gameplay_verified=gameplay_verified)
    return {**result, "provider": provider}
