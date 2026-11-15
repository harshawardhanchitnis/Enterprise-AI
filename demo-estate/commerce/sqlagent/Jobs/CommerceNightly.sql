EXEC msdb.dbo.sp_add_job @job_name=N'Commerce warehouse load', @enabled=1,
    @description=N'Loads landed orders into fact_sales and checks daily sales.';
EXEC msdb.dbo.sp_add_jobstep @job_name=N'Commerce warehouse load', @step_id=1,
    @step_name=N'Run SSIS package', @subsystem=N'SSIS', @on_success_action=3, @on_fail_action=2,
    @command=N'/ISSERVER "\SSISDB\Commerce\Daily\CommerceDaily.dtsx"';
EXEC msdb.dbo.sp_add_jobstep @job_name=N'Commerce warehouse load', @step_id=2,
    @step_name=N'Verify the daily totals', @subsystem=N'TSQL', @database_name=N'CommerceOps',
    @command=N'EXEC [dbo].[VerifySales];';
EXEC msdb.dbo.sp_add_jobschedule @job_name=N'Commerce warehouse load', @name=N'Daily warehouse schedule',
    @enabled=1, @freq_type=4, @freq_interval=1, @freq_subday_type=1, @active_start_time=23000;
