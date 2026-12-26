-- SLA compliance ranking by unit. Each priority has its own target
-- (hours), so compliance is evaluated per request before aggregating.
-- RANK() shows the unit position without hiding ties.
WITH evaluated AS (
    SELECT
        r.unit_id,
        r.priority,
        r.resolution_hours,
        CASE r.priority
            WHEN 'critical' THEN 8
            WHEN 'high' THEN 24
            WHEN 'medium' THEN 48
            WHEN 'low' THEN 72
        END AS sla_target_hours
    FROM fact_request r
    WHERE r.status = 'resolved'
),
by_unit AS (
    SELECT
        unit_id,
        COUNT(*) AS resolved_requests,
        SUM(CASE WHEN resolution_hours <= sla_target_hours THEN 1 ELSE 0 END)
            AS within_sla,
        ROUND(AVG(resolution_hours), 2) AS avg_resolution_hours
    FROM evaluated
    GROUP BY unit_id
)
SELECT
    RANK() OVER (ORDER BY 100.0 * b.within_sla / b.resolved_requests DESC)
        AS sla_rank,
    u.unit_name,
    b.resolved_requests,
    b.within_sla,
    ROUND(100.0 * b.within_sla / b.resolved_requests, 1) AS sla_compliance_pct,
    b.avg_resolution_hours
FROM by_unit b
JOIN dim_unit u ON u.unit_id = b.unit_id
ORDER BY sla_rank, u.unit_name;
