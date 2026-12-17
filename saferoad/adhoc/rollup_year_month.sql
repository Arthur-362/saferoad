-- Итоги по году и месяцу с промежуточными суммами (ROLLUP — есть в Spark SQL, нет в H2)
SELECT d_year, d_month, COUNT(*) AS accidents, SUM(casualties) AS casualties
FROM v_fact WHERE dataset_id = {ds}
GROUP BY ROLLUP (d_year, d_month)
ORDER BY d_year, d_month
