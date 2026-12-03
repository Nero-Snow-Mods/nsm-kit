"""nsm-installer: Nero Snow Mods' player installer (being moved out of Resident Evil REmix; see the package README)."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("nsm-installer")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0.0.0"
