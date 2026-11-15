:On Error exit
IF DB_ID(N'CommerceOps') IS NOT NULL
    THROW 51000, 'CommerceOps already exists. Select an empty local demo instance.', 1;
GO
CREATE DATABASE CommerceOps;
GO
USE CommerceOps;
GO
:r .\warehouse\00_schema.sql
GO
:r .\warehouse\01_seed.sql
GO
:r .\warehouse\02_load.sql
GO
:r .\warehouse\03_reporting_view.sql
GO
