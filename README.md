# Bin Packer

A small utility for "given a large directory with many files,
create many smaller directories (bins) and fill them up"

## Usage

```shell
# Runs with a default of 20 files per subdirectory
python binpack.py /path/to/superlarge-dir

# Configures the number of files per directory to
# instead be 30 files per directory
python binpack.py my_root_dir_of_files --max-files-per-dir 30
python binpack.py my_root_dir_of_files -f 30

# Runs through the program but doesn't actually create any directories
# or files
python binpack.py my_root_dir_of_files --dry-run

# Uses a specific prefix (defaults to pre-existing prefix if run previously, otherwise
# defaults to dir_)
python binpack.py my_root_dir_of_files --prefix "foo_bar_"
python binpack.py my_root_dir_of_files -p "foo_bar_"

# Shows the help menu
python binpack.py --help
```
