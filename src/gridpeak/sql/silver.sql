-- Duplicate periods within a source are rejected by the staging primary key.
-- Prefer historical outturns when rolling observations are revised.
CREATE OR REPLACE TABLE silver AS
SELECT day, period, demand_mw, source
FROM incoming
QUALIFY row_number() OVER (
    PARTITION BY day, period ORDER BY (source = 'rolling'), source
) = 1;

CREATE OR REPLACE TABLE daily AS
SELECT day, count(*) AS periods, min(period) AS first_period, max(period) AS last_period,
       max(demand_mw) AS peak_mw, avg(demand_mw) AS mean_mw
FROM silver GROUP BY day ORDER BY day;
