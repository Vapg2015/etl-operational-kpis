-- KPIs by unit and month: request volume, resolution rate, average
-- resolution time and operational cost per resolved request.
-- Costs are monthly aggregates, so they are joined at unit/month grain.
WITH monthly_requests AS (
    SELECT
        unit_id,
        strftime('%Y-%m', created_at) AS month,
        COUNT(*) AS total_requests,
        SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) AS resolved_requests,
        ROUND(AVG(resolution_hours), 2) AS avg_resolution_hours
    FROM fact_request
    GROUP BY unit_id, month
),
monthly_costs AS (
    SELECT unit_id, month, ROUND(SUM(amount), 2) AS total_cost
    FROM fact_monthly_cost
    GROUP BY unit_id, month
)
SELECT
    u.unit_name,
    r.month,
    r.total_requests,
    r.resolved_requests,
    ROUND(100.0 * r.resolved_requests / r.total_requests, 1) AS resolution_rate_pct,
    r.avg_resolution_hours,
    c.total_cost,
    ROUND(c.total_cost / NULLIF(r.resolved_requests, 0), 2) AS cost_per_resolved
FROM monthly_requests r
JOIN dim_unit u ON u.unit_id = r.unit_id
LEFT JOIN monthly_costs c
    ON c.unit_id = r.unit_id AND c.month = r.month
ORDER BY r.month, u.unit_name;
