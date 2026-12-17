-- Рейтинг районов внутри каждого года и изменение к прошлому году (RANK + LAG)
WITH y AS (SELECT d_year, region, SUM(n) AS n FROM agg_month WHERE dataset_id = {ds} GROUP BY d_year, region)
SELECT d_year, region, n,
       RANK() OVER (PARTITION BY d_year ORDER BY n DESC) AS rnk,
       ROUND(100.0 * (n - LAG(n) OVER (PARTITION BY region ORDER BY d_year)) / LAG(n) OVER (PARTITION BY region ORDER BY d_year), 1) AS growth_pct
FROM y ORDER BY d_year, rnk
