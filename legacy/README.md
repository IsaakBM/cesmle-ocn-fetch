# Historical ocean workflows

The [workflow index](workflows.csv) groups preserved scripts by source and role.
Patterns are relative to this folder. The last column points to code to review
in the current project. A reference does not imply scientific equivalence.

- [Earlier Slurm workflows](scripts/slurm/) cover GLORYS and CESM preparation,
  regridding and historical batch dependencies.
- [Deprecated routes](deprecated/README.md) retain the original relative paths
  for CESM acquisition, obsolete discovery, transfers and coastal gap patches.

The [navigation checks](../tests/test_repository_navigation.py) require one
classification per historical script and check that the [paper inventory](../data/manifests/paper_products.csv)
selects current runners. They never run historical commands. Layer and pelagic
runners still on main have a [separate branch decision](../docs/README.md).
Their [shared discovery helper](../scripts/lib/delivery/vertical_subtrees.sh)
belongs with the six main entry points. The bins and pelagic zones represent
historical averages. They cannot substitute for native depth centres.
