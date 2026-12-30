-- Two unlabeled calendar rows align the last observed day with tomorrow's target.
-- For target T, all observed values end at T-2 or earlier.
CREATE OR REPLACE TABLE gold AS
WITH calendar AS (
    SELECT day, peak_mw FROM daily
    UNION ALL SELECT max(day) + 1, NULL FROM daily
    UNION ALL SELECT max(day) + 2, NULL FROM daily
), features AS (
    SELECT day AS target_day, peak_mw,
           lag(peak_mw, 2) OVER w AS lag_2,
           lag(peak_mw, 3) OVER w AS lag_3,
           lag(peak_mw, 7) OVER w AS lag_7,
           lag(peak_mw, 14) OVER w AS lag_14,
           lag(peak_mw, 28) OVER w AS lag_28,
           avg(peak_mw) OVER recent AS mean_7,
           stddev_pop(peak_mw) OVER recent AS std_7,
           avg(peak_mw) OVER (ORDER BY day ROWS BETWEEN 29 PRECEDING AND 2 PRECEDING) AS mean_28,
           isodow(day) AS weekday,
           (isodow(day) >= 6)::INTEGER AS weekend,
           sin(2 * pi() * dayofyear(day) / 365.25) AS annual_sin,
           cos(2 * pi() * dayofyear(day) / 365.25) AS annual_cos
    FROM calendar
    WINDOW w AS (ORDER BY day), recent AS (ORDER BY day ROWS BETWEEN 8 PRECEDING AND 2 PRECEDING)
)
SELECT * FROM features
WHERE target_day >= (SELECT min(day) + 29 FROM daily)
  AND target_day <> (SELECT max(day) + 1 FROM daily)
ORDER BY target_day;
