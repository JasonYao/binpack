from argparse import ArgumentParser
from argparse import ArgumentTypeError
from argparse import RawDescriptionHelpFormatter
from dataclasses import astuple
from dataclasses import dataclass
from json import dump as json_dump
from json import load as json_load
from logging import DEBUG
from logging import ERROR
from logging import INFO
from logging import StreamHandler
from logging import getLogger
from pathlib import Path
from sys import stdout

######
# Default configs
######

# Set the desired number of filers per subdirectory.
# If an explicit max file number is passed in, use
# that value instead
DEFAULT_MAX_NUMBER_OF_FILES_PER_BIN = 20

DEFAULT_SUB_DIRECTORY_PREFIX = "dir_"

######
# Constants
######

# This file in the top root-level directory will contain
# information about the last fully-or-partially-filled subdirectory,
# allowing for any new files added to the directory to be efficiently
# packed
BINPACK_CACHE_FILE_NAME = ".binpack.json"
IGNORED_FILES = {".DS_Store", BINPACK_CACHE_FILE_NAME}


######
# Liminal vals
######


@dataclass(frozen=True)
class InitializingVals:
    starting_num: int
    prefix: str

    @staticmethod
    def from_dict(data: dict) -> "InitializingVals":
        return InitializingVals(
            starting_num=int(data["starting_num"]), prefix=data["prefix"]
        )


@dataclass(frozen=True)
class PackingRound:
    current_dir_num: int
    consideration_set: frozenset[Path]
    packing_round: int


######
# Application logic
######


def main() -> None:
    """
    Main function to process command-line arguments and start the script.
    """
    parser = create_parser()
    args = parser.parse_args()

    verbosity = ERROR
    match args.verbose:
        case 0:
            verbosity = ERROR
        case 1:
            verbosity = INFO
        case _ if args.verbose >= 2:
            verbosity = DEBUG
    root_dir: Path = args.directory

    initializing_vals = load(root_dir, args.prefix)
    manager = BinPacker(
        max_files_per_dir=args.max_files_per_dir,
        verbosity=verbosity,
        is_dry_run=args.dry_run,
        prefix=initializing_vals.prefix,
    )
    finishing_vals = manager.pack(root_dir, initializing_vals.starting_num)
    manager.dump(root_dir, finishing_vals)


def load(root_dir: Path, cmdline_prefix: str) -> InitializingVals:
    """
    Initialization order here is as follows:
    - Prefix can be overridden by the command line and has the highest priority
      unless it's the default value
    - Cached initialization vals take secondary priority
    - No values will default to doing a directory scan with the given prefix
      to identify possible existing setups
    - Otherwise, we default to the default prefix and 0 as the starting point
    """
    cached_path = root_dir.joinpath(BINPACK_CACHE_FILE_NAME)

    # Commandline
    prefix = cmdline_prefix
    starting_num = 0

    # If we have cached values from previous runs, use that
    if cached_path.is_file():
        with cached_path.open("r") as fp:
            cached_vals = InitializingVals.from_dict(json_load(fp))
            starting_num = max(starting_num, cached_vals.starting_num)

            if cmdline_prefix == DEFAULT_SUB_DIRECTORY_PREFIX:
                return cached_vals
            else:
                return InitializingVals(
                    prefix=prefix,
                    starting_num=starting_num,
                )

    # If we don't have the cached values, we'll do a directory
    # scan based off of the current prefix, grab the latest one
    # by name and use the starting number
    dir_nums = [
        int(str(item.name).replace(prefix, ""))
        for item in root_dir.iterdir()
        if item.is_dir() and str(item.name).startswith(prefix)
    ]
    dir_nums.append(starting_num)
    starting_num = max(dir_nums)

    return InitializingVals(
        prefix=prefix,
        starting_num=starting_num,
    )


class BinPacker:
    def __init__(
        self,
        max_files_per_dir: int,
        verbosity: int,
        is_dry_run: bool,
        prefix: str,
    ):
        self.max_files_per_dir = max_files_per_dir
        self.logger = getLogger(__name__)
        self.logger.setLevel(verbosity)
        handler = StreamHandler(stdout)
        handler.setLevel(verbosity)
        self.logger.addHandler(handler)
        self.is_dry_run = is_dry_run
        self.prefix = prefix

    def pack(self, root_dir: Path, starting_num: int) -> InitializingVals:
        starting_files = files_to_consider(root_dir)
        self.logger.info(
            f"Consideration set of files contains {len(starting_files)} files"
        )
        for starting_file in starting_files:
            self.logger.debug(f"\t{starting_file}")

        queue = [
            PackingRound(
                current_dir_num=starting_num,
                consideration_set=starting_files,
                packing_round=0,
            )
        ]

        while len(queue) > 0:
            current_dir_num, consideration_set, packing_round = astuple(queue.pop())

            # Base condition 1: If there's nothing to consider, we bail out
            if len(consideration_set) == 0:
                self.logger.info("No more files in consideration set to move")
                return InitializingVals(
                    starting_num=current_dir_num,
                    prefix=self.prefix,
                )

            current_dir = root_dir.joinpath(f"{self.prefix}{current_dir_num:03d}")

            # Makes sure that the directory exists
            if not self.is_dry_run:
                current_dir.mkdir(exist_ok=True)

            # Checks if there is a partially-filled existing directory
            num_files_already_in_dir = len(files_to_consider(current_dir))

            self.logger.info(
                f"({len(consideration_set)} files remaining) Packing round {packing_round} (dir: {current_dir_num:03d}): ({num_files_already_in_dir}/{self.max_files_per_dir} files)"
            )

            # Base condition 2: If we're already over the max packing for this dir,
            # just continue on to the next subdirectory to pack
            if num_files_already_in_dir >= self.max_files_per_dir:
                self.logger.debug(
                    f"Packing round {packing_round} (dir: {current_dir_num:03d}): Directory filled, moving to next dir"
                )

                # Mark the directory as filled if we're already filled up
                if not self.is_dry_run:
                    current_dir.joinpath(BINPACK_CACHE_FILE_NAME).touch(exist_ok=True)

                queue.append(
                    PackingRound(
                        current_dir_num=current_dir_num + 1,
                        consideration_set=consideration_set,
                        packing_round=packing_round + 1,
                    )
                )
                continue

            # Otherwise, we start filling
            num_files_to_pack = self.max_files_per_dir - num_files_already_in_dir

            files_to_move: frozenset[Path] = frozenset(
                list(consideration_set)[:num_files_to_pack]
            )
            self.logger.debug(
                f"Packing round {packing_round} (dir: {current_dir_num:03d}): Packing {len(files_to_move)} files into: {current_dir}"
            )

            for file in files_to_move:
                new_file = current_dir.joinpath(file.name)

                # Case 1: If a file already exists in that directory with the same name, we log an error and
                # continue on
                if new_file.is_file():
                    self.logger.error(
                        f"\t[FAIL] {file} already exists in potential bin {current_dir}"
                    )
                    continue

                # Case 2: No name-clash occurs, so we try and do the file move
                if self.is_dry_run:
                    self.logger.debug(
                        f"\t(dry run) Packing round {packing_round} (dir: {current_dir_num:03d}): Simulating move of {file} to {new_file}"
                    )
                else:
                    self.logger.debug(
                        f"\tPacking round {packing_round} (dir: {current_dir_num:03d}): Moving {file} to {new_file}"
                    )
                    file.rename(new_file)

            # After doing file moves, we keep moving on
            queue.append(
                PackingRound(
                    current_dir_num=current_dir_num + 1,
                    consideration_set=consideration_set - files_to_move,
                    packing_round=packing_round + 1,
                )
            )
        raise RuntimeError("Should have errored out by now")

    def dump(self, root_dir: Path, finishing_vals: InitializingVals) -> None:
        cached_file = root_dir.joinpath(BINPACK_CACHE_FILE_NAME)

        if self.is_dry_run:
            self.logger.info(
                f"(dry run) Simulating cache updating with {finishing_vals} to {cached_file}"
            )
            return

        data = {
            "starting_num": finishing_vals.starting_num,
            "prefix": finishing_vals.prefix,
        }
        self.logger.info(f"Updating cache with {finishing_vals} to {cached_file}")
        with cached_file.open("w") as fp:
            json_dump(data, fp, indent=4)


######
# Helpers
######


def create_parser() -> ArgumentParser:
    parser = ArgumentParser(
        description="binpack: Single directory file splitting",
        formatter_class=RawDescriptionHelpFormatter,
        epilog="""Examples:
    # Organizes a large directory of many files into many subdirectories of
    # at most 20 files per subdirectory
    python binpack.py my_root_dir_of_files
    
    # Configures the number of files per directory to
    # instead be 30 files per directory
    python binpack.py my_root_dir_of_files --max-files-per-dir 30
    python binpack.py my_root_dir_of_files -f 30

    # Calculates all file movements and outputs a stats block
    # showcasing expected behavior without dry run
    python binpack.py my_root_dir_of_files --dry-run
    
    # Uses a specific prefix (defaults to pre-existing prefix if run previously, otherwise
    # defaults to dir_)
    python binpack.py my_root_dir_of_files --prefix "foo_bar_"
    python binpack.py my_root_dir_of_files -p "foo_bar_"

    # Shows this help menu
    python binpack.py --help""",
    )

    parser.add_argument(
        "directory",
        type=valid_dir,
        help="The directory whose files you're looking to pack into sub directories",
    )

    parser.add_argument(
        "-f",
        "--max-files-per-dir",
        type=int,
        default=DEFAULT_MAX_NUMBER_OF_FILES_PER_BIN,
        help=f"The max number of files to put per bin (default: {DEFAULT_MAX_NUMBER_OF_FILES_PER_BIN} files)",
    )

    parser.add_argument(
        "-p",
        "--prefix",
        type=str,
        default=DEFAULT_SUB_DIRECTORY_PREFIX,
        help=f"The prefix for each subdirectory (default: {DEFAULT_SUB_DIRECTORY_PREFIX})",
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generates stats for the expected file moves (default: False)",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="Emits more verbose debugging information the more -v values are passed in",
    )

    return parser


def valid_dir(raw_dir: str) -> Path:
    normalized_dir = Path(raw_dir)
    if not normalized_dir.is_dir():
        raise ArgumentTypeError(f"{raw_dir} is not a valid directory")
    return normalized_dir.resolve()


def files_to_consider(dirpath: Path) -> frozenset[Path]:
    if not dirpath.is_dir():
        return frozenset()

    fileset = {
        item
        for item in dirpath.iterdir()
        if item.is_file() and str(item.name) not in IGNORED_FILES
    }
    return frozenset(fileset)


if __name__ == "__main__":
    main()
