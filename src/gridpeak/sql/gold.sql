-- The worker binds the same observation delay for all training and inference rows.
CREATE OR REPLACE TABLE gold AS
WITH calendar AS (
    SELECT day, peak_mw FROM daily
    UNION ALL SELECT (SELECT max(day) FROM daily) + i::INTEGER, NULL
    FROM range(1, $horizon + 1) AS offsets(i)
), features AS (
    SELECT day AS target_day, peak_mw,
           lag(peak_mw, $horizon) OVER w AS latest_peak,
           lag(peak_mw, $horizon + 1) OVER w AS previous_peak,
           lag(peak_mw, 7) OVER w AS lag_7,
           lag(peak_mw, 14) OVER w AS lag_14,
           lag(peak_mw, 28) OVER w AS lag_28,
           avg(peak_mw) OVER recent AS mean_7,
           stddev_pop(peak_mw) OVER recent AS std_7,
           avg(peak_mw) OVER (ORDER BY day ROWS BETWEEN ($horizon + 27) PRECEDING AND $horizon PRECEDING) AS mean_28,
           isodow(day) AS weekday,
           (isodow(day) >= 6)::INTEGER AS weekend,
           sin(2 * pi() * dayofyear(day) / 365.25) AS annual_sin,
           cos(2 * pi() * dayofyear(day) / 365.25) AS annual_cos
    FROM calendar
    WINDOW w AS (ORDER BY day), recent AS (ORDER BY day ROWS BETWEEN ($horizon + 6) PRECEDING AND $horizon PRECEDING)
)
SELECT * FROM features
WHERE target_day >= (SELECT min(day) + $horizon + 27 FROM daily)
  AND (peak_mw IS NOT NULL OR target_day = (SELECT max(day) + $horizon FROM daily))
ORDER BY target_day;
