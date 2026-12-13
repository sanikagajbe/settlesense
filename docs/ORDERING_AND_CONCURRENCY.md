# Event ordering and concurrency

## What ordering means

Kafka guarantees order only within one partition. The original SettleSense layout
put lifecycle event types on separate single-partition topics. That ordered each
event type independently, but it could not guarantee that a trade's execution,
confirmation, instructions, and settlement update arrived in lifecycle order.

## Selected layout

New events use the `settlement.events` topic with six partitions and `trade_id` as
the Kafka key. Kafka sends all records with the same key to one partition, where
their append order is preserved. The six partitions allow independent trades to
be assigned across multiple worker consumers. The development broker has one
replica, so this is a concurrency demonstration and not a highly available setup.

The worker still subscribes to the old event topics. This keeps existing records
readable during migration. Events replayed from a legacy dead-letter record return
to that event's original legacy topic; new events go to the shared topic.

| Layout | Ordering guarantee | Parallelism | Trade-off |
| --- | --- | --- | --- |
| One topic per event type | Within each event topic partition only | Each topic can be consumed independently | No cross-event lifecycle order for a trade |
| One keyed lifecycle topic | Within the trade's partition across event types | Different trade keys spread over six partitions | Consumers share lifecycle topic traffic |

The shared layout is selected because this worker processes every lifecycle event
and trade state depends on sequence across event types. The Kafka key supplies
per-trade log order; the database remains the correctness boundary if events are
duplicated, replayed, or delivered out of order.

## Database and outbox safeguards

The outbox publisher selects only an event whose earlier sequence for that trade
has already been published. A transiently failing predecessor therefore holds
later events for that trade while unrelated trades can continue. A dead-lettered
outbox event also holds later lifecycle events until replay succeeds.

Event processing locks the referenced trade row before checking the event ID and
updating its lifecycle state. PostgreSQL serializes competing deliveries for the
same trade; the event ID makes a duplicate a no-op, and the sequence guard prevents
an older event from rolling state backward. These rules are tested alongside the
Kafka partition behavior.

## Integration checks

GitHub Actions starts PostgreSQL and Redpanda, creates a dedicated database named
`settlesense_integration`, and runs the integration suite. The tests check two
consumers sharing partitions, keyed event order, concurrent outbox publishers,
duplicate and out-of-order database writes, worker termination before offset
commit, and outbox recovery after stopping and restarting Redpanda. The local
suite is opt-in because it resets its dedicated database; never point
`SETTLESENSE_TEST_DATABASE_URL` at a database containing user data.
