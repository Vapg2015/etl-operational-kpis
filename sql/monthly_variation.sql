-- Month-over-month variation of request volume per unit, using LAG()
-- to compare each month with the previous one and a 3-month moving
-- average to smooth seasonal noise.
WITH monthly AS (
    SELECT
        unit_id,
        strftime('%Y-%m', created_at) AS month,
        COUNT(*) AS total_requests
    FROM fact_request
    GROUP BY unit_id, month
)
SELECT
    u.unit_name,
    m.month,
    m.total_requests,
    LAG(m.total_requests) OVER (
        PARTITION BY m.unit_id ORDER BY m.month
    ) AS previous_month_requests,
    ROUND(
        100.0 * (m.total_requests - LAG(m.total_requests) OVER (
            PARTITION BY m.unit_id ORDER BY m.month
        )) / NULLIF(LAG(m.total_requests) OVER (
            PARTITION BY m.unit_id ORDER BY m.month
        ), 0),
        1
    ) AS variation_pct,
    ROUND(
        AVG(m.total_requests) OVER (
            PARTITION BY m.unit_id ORDER BY m.month
            ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
        ),
        1
    ) AS moving_avg_3m
FROM monthly m
JOIN dim_unit u ON u.unit_id = m.unit_id
ORDER BY u.unit_name, m.month;
