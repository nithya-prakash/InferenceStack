-- Which /api/** path a row is for, so analytics can keep counting predictions only once /api/v1/usage exists.
-- Before this migration /api/v1/predict was the only endpoint, so existing rows (and inserts that omit the column,
-- like analytics/tests/fixture.sql) get that value. The gateway always writes the column itself.
ALTER TABLE request_log ADD COLUMN endpoint TEXT NOT NULL DEFAULT '/api/v1/predict';
