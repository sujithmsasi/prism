"""Stories of changes that come late, again or mixed in one file (D61, D205), each with the value that must be current
at the end. The engine tests load them row by row, and the shared test cases load them as whole files (D229)."""

# Each story is about one key. A step is a file: operation, sequence and value of its changes. "--" is no sequence, as in
# a full load. The last word is the value that is current at the end, in both tables, or None.
STORIES = {
    "the first file again after a delete": ("I05a | D10a | I05a", None),
    "a late update from before the delete": ("I05a | D10a | U07x", None),
    "insert and delete in one file, then the insert again": ("I05a D10a | I05a", None),
    "made again after the delete": ("I05a | D10a | I12b", "b"),
    "made again, with a late update in the same file": ("I05a | D10a | U07x I12b", "b"),
    "an older update": ("I05a | U20b | U10x", "b"),
    "the last file again": ("I05a | U20b | U20b", "b"),
    "an insert at the sequence of the delete": ("I05a | D10a | I10b", None),
    "the sequence starts again after a new full load": ("I50a | U60b | I--c | U01d", "d"),
    "a delete after a new full load": ("I50a | D60a | I--c | D01c", None),
    "made again after a new full load": ("I50a | D60a | I--c | D01c | I02d", "d"),
    "a full load and a change with a low sequence in one file": ("I50a | I--c U01d", "c"),
    "a full load row after changes in one file": ("I05a U10b I--c", "c"),
    # The record hash is made of the values, so an update and its delete have the same one
    "an update and its delete in one file": ("I05a | U10b D11b", None),
    "made, deleted and made again in one file": ("I10b D11b I12b", "b"),
    "changed, deleted and made again in one file": ("I05a | U10b D11b I12b", "b"),
    "a late change and a new one with the same values": ("I05b | U10c | U07a U12a", "a"),
    "a corrected file with the same sequences": ("I05a | U10b | U10c", "b"),
    "a delete at the sequence of the current version": ("I05a | U10b | D10b", "b"),
    # Two limits that D205 names: the datalake keeps no row of these changes, so their sequence is not known later
    "a delete that comes before the insert": ("D10a | I05a", "a"),
    "a late change after one that changed no value": ("I05a | U20a | U10x", "x"),
}
