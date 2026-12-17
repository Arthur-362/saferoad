-- Скользящее среднее за 7 дней и рост к тому же дню неделей ранее (оконные функции + CTE)
WITH daily AS (
  SELECT d.full_date, SUM(a.n) AS n FROM agg_day a JOIN dim_date d ON d.date_key = a.date_key
  WHERE a.dataset_id = {ds} GROUP BY d.full_date)
SELECT full_date, n,
       ROUND(AVG(n) OVER (ORDER BY full_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 1) AS ma7,
       n - LAG(n, 7) OVER (ORDER BY full_date) AS diff_vs_week_ago
FROM daily ORDER BY full_date DESC
