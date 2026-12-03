"""nsm-installer: Nero Snow Mods' player installer, moved from Resident Evil REmix's installer (REmix main 8dc7f3cf) and
made game-agnostic: a mod configures it only through its nsm-product.json (DESIGN #8). See the package README.

Parts: product (the product file, its schema and validator), games (finding games), game (a game folder's records and
checks), engine (install, uninstall, status, locate), reframework (REFramework from the player's download), cli (the
nsm-install command line), files (hashing, copying, patterns), errors (exit codes)."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nsm-installer")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0.0.0"
