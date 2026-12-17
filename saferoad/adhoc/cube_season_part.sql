-- Куб «сезон × время суток»: все комбинации и итоги (CUBE), доля тяжёлых
SELECT season, part_of_day, COUNT(*) AS accidents,
       ROUND(100.0 * SUM(CASE WHEN is_severe THEN 1 ELSE 0 END) / COUNT(*), 1) AS severe_pct
FROM v_fact WHERE dataset_id = {ds}
GROUP BY CUBE (season, part_of_day)
ORDER BY season, part_of_day
