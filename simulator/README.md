# Simulator

The simulator logic currently lives in `backend/settlesense/simulation.py` so API-triggered runs share the same validation and persistence flow. It supports a seed, an explicit `as_of_date`, scenario selection, and batches up to 1,000 trades.

Available synthetic scenarios: successful settlement, insufficient cash, insufficient securities, instruction mismatch, counterparty delay, duplicate event, out-of-order delivery, and corrected instructions. Event IDs and trade terms are deterministic for a given seed and `as_of_date`; each submitted run gets its own trade IDs so repeated requests do not collide in the database.

Assumptions: trade values and resource availability are randomly generated; counterparties and accounts are fictional; the settlement calendar skips weekends but not market holidays; no proprietary or real account data is used.
