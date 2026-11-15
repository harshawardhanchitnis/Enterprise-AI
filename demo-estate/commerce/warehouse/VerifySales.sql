CREATE PROCEDURE dbo.VerifySales AS
BEGIN
    SELECT order_day, segment, net_revenue_cents FROM dbo.v_daily_sales;
END;
GO
