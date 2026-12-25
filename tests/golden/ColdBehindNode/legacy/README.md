# ColdBehindNode: two cold-standby branches behind one node

A transformer feeds node `J`, and `J` feeds (through a hierarchy) two of the
three pumps of a cold-standby group. When `J` goes down and comes back, two
cold paths change at once through the *node* cascade, not through a block of
their own. The port used to crash there (no stream for the switch time), and
without that crash it left `Pump_2` running where Raptor 7 puts it in standby
(`RBDNodeObj.ReconfigureNode`, the "Chuck 8/21/04" block).

`input.rbd` was built with `build_from_spec`. Real Raptor 7.0.12 ran it under
Wine (4 runs of 600 units; Final Results, End of Run and Detailed Event Log
ticked). Captured 2026-12-25. The event log is byte-exact.
