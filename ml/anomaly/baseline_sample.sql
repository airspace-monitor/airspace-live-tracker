COPY (
  SELECT h3_r4, median_density, mad_density
  FROM agg.baseline_h3_how
  WHERE n_weeks >= 3
  ORDER BY h3_r4, hour_of_week
  LIMIT 2000
) TO STDOUT WITH CSV HEADER;
