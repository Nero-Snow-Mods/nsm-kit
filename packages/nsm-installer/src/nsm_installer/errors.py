"""Exit codes and InstallError: every refusal or failure of the engine (engine.py) carries the exit code the command line
returns and details for --json. Codes 0-8 are REmix's (its DESIGN #56, #472); 9 is new (DESIGN #13)."""

OK = 0              # done
FAILED = 1          # failed; what this run wrote was taken back
USAGE = 2           # bad arguments, or a product file that doesn't validate
MISSING = 3         # something needed is missing: the game, REFramework, a pack's source game, its build, the core
NOT_INSTALLED = 4   # uninstall: the unit isn't installed
CONFLICT = 5        # files in the way: changed since install, or not ours; REFramework: a dinput8.dll that isn't one
BUSY = 6            # the game or another install is running
CANCELLED = 7       # cancelled; the unit being installed was taken back out
NO_SPACE = 8        # not enough free space (checked before anything is written)
NEWER = 9           # a newer version of the product is installed (DESIGN #13); --allow-older installs anyway
LEAVES = 10         # an install would leave installed packs older than this release works with: they are listed;
                    # --accept-removals uninstalls them once the build succeeded (DESIGN #21)
UNPLAYABLE = 11     # the parts picked of the packs aren't playable together (a part's needs, #50): nothing built


class InstallError(Exception):
    """A refusal or failure, with the exit code the command line returns and details for --json."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details
