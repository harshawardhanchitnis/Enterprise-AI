IF DB_NAME() <> N'CedarlineTempSample'
    THROW 50000, N'Select the dedicated CedarlineTempSample database first.', 1;

SET XACT_ABORT ON;

BEGIN TRANSACTION;

CREATE TABLE [dw].[dim_date] (
    date_key DATE NOT NULL PRIMARY KEY,
    year_no BIGINT NOT NULL,
    month_no BIGINT NOT NULL,
    month_label NVARCHAR(250) NOT NULL,
    quarter_no BIGINT NOT NULL
);

INSERT INTO [dw].[dim_date] (date_key, year_no, month_no, month_label, quarter_no) VALUES
    (N'2025-01-01', 2025, 1, N'2025-01', 1),
    (N'2025-01-02', 2025, 1, N'2025-01', 1),
    (N'2025-01-03', 2025, 1, N'2025-01', 1),
    (N'2025-01-04', 2025, 1, N'2025-01', 1),
    (N'2025-01-05', 2025, 1, N'2025-01', 1),
    (N'2025-01-06', 2025, 1, N'2025-01', 1),
    (N'2025-01-07', 2025, 1, N'2025-01', 1),
    (N'2025-01-08', 2025, 1, N'2025-01', 1),
    (N'2025-01-09', 2025, 1, N'2025-01', 1),
    (N'2025-01-10', 2025, 1, N'2025-01', 1),
    (N'2025-01-11', 2025, 1, N'2025-01', 1),
    (N'2025-01-12', 2025, 1, N'2025-01', 1),
    (N'2025-01-13', 2025, 1, N'2025-01', 1),
    (N'2025-01-14', 2025, 1, N'2025-01', 1),
    (N'2025-01-15', 2025, 1, N'2025-01', 1),
    (N'2025-01-16', 2025, 1, N'2025-01', 1),
    (N'2025-01-17', 2025, 1, N'2025-01', 1),
    (N'2025-01-18', 2025, 1, N'2025-01', 1),
    (N'2025-01-19', 2025, 1, N'2025-01', 1),
    (N'2025-01-20', 2025, 1, N'2025-01', 1),
    (N'2025-01-21', 2025, 1, N'2025-01', 1),
    (N'2025-01-22', 2025, 1, N'2025-01', 1),
    (N'2025-01-23', 2025, 1, N'2025-01', 1),
    (N'2025-01-24', 2025, 1, N'2025-01', 1),
    (N'2025-01-25', 2025, 1, N'2025-01', 1),
    (N'2025-01-26', 2025, 1, N'2025-01', 1),
    (N'2025-01-27', 2025, 1, N'2025-01', 1),
    (N'2025-01-28', 2025, 1, N'2025-01', 1),
    (N'2025-01-29', 2025, 1, N'2025-01', 1),
    (N'2025-01-30', 2025, 1, N'2025-01', 1),
    (N'2025-01-31', 2025, 1, N'2025-01', 1),
    (N'2025-02-01', 2025, 2, N'2025-02', 1),
    (N'2025-02-02', 2025, 2, N'2025-02', 1),
    (N'2025-02-03', 2025, 2, N'2025-02', 1),
    (N'2025-02-04', 2025, 2, N'2025-02', 1),
    (N'2025-02-05', 2025, 2, N'2025-02', 1),
    (N'2025-02-06', 2025, 2, N'2025-02', 1),
    (N'2025-02-07', 2025, 2, N'2025-02', 1),
    (N'2025-02-08', 2025, 2, N'2025-02', 1),
    (N'2025-02-09', 2025, 2, N'2025-02', 1),
    (N'2025-02-10', 2025, 2, N'2025-02', 1),
    (N'2025-02-11', 2025, 2, N'2025-02', 1),
    (N'2025-02-12', 2025, 2, N'2025-02', 1),
    (N'2025-02-13', 2025, 2, N'2025-02', 1),
    (N'2025-02-14', 2025, 2, N'2025-02', 1),
    (N'2025-02-15', 2025, 2, N'2025-02', 1),
    (N'2025-02-16', 2025, 2, N'2025-02', 1),
    (N'2025-02-17', 2025, 2, N'2025-02', 1),
    (N'2025-02-18', 2025, 2, N'2025-02', 1),
    (N'2025-02-19', 2025, 2, N'2025-02', 1),
    (N'2025-02-20', 2025, 2, N'2025-02', 1),
    (N'2025-02-21', 2025, 2, N'2025-02', 1),
    (N'2025-02-22', 2025, 2, N'2025-02', 1),
    (N'2025-02-23', 2025, 2, N'2025-02', 1),
    (N'2025-02-24', 2025, 2, N'2025-02', 1),
    (N'2025-02-25', 2025, 2, N'2025-02', 1),
    (N'2025-02-26', 2025, 2, N'2025-02', 1),
    (N'2025-02-27', 2025, 2, N'2025-02', 1),
    (N'2025-02-28', 2025, 2, N'2025-02', 1),
    (N'2025-03-01', 2025, 3, N'2025-03', 1),
    (N'2025-03-02', 2025, 3, N'2025-03', 1),
    (N'2025-03-03', 2025, 3, N'2025-03', 1),
    (N'2025-03-04', 2025, 3, N'2025-03', 1),
    (N'2025-03-05', 2025, 3, N'2025-03', 1),
    (N'2025-03-06', 2025, 3, N'2025-03', 1),
    (N'2025-03-07', 2025, 3, N'2025-03', 1),
    (N'2025-03-08', 2025, 3, N'2025-03', 1),
    (N'2025-03-09', 2025, 3, N'2025-03', 1),
    (N'2025-03-10', 2025, 3, N'2025-03', 1),
    (N'2025-03-11', 2025, 3, N'2025-03', 1),
    (N'2025-03-12', 2025, 3, N'2025-03', 1),
    (N'2025-03-13', 2025, 3, N'2025-03', 1),
    (N'2025-03-14', 2025, 3, N'2025-03', 1),
    (N'2025-03-15', 2025, 3, N'2025-03', 1),
    (N'2025-03-16', 2025, 3, N'2025-03', 1),
    (N'2025-03-17', 2025, 3, N'2025-03', 1),
    (N'2025-03-18', 2025, 3, N'2025-03', 1),
    (N'2025-03-19', 2025, 3, N'2025-03', 1),
    (N'2025-03-20', 2025, 3, N'2025-03', 1),
    (N'2025-03-21', 2025, 3, N'2025-03', 1),
    (N'2025-03-22', 2025, 3, N'2025-03', 1),
    (N'2025-03-23', 2025, 3, N'2025-03', 1),
    (N'2025-03-24', 2025, 3, N'2025-03', 1),
    (N'2025-03-25', 2025, 3, N'2025-03', 1),
    (N'2025-03-26', 2025, 3, N'2025-03', 1),
    (N'2025-03-27', 2025, 3, N'2025-03', 1),
    (N'2025-03-28', 2025, 3, N'2025-03', 1),
    (N'2025-03-29', 2025, 3, N'2025-03', 1),
    (N'2025-03-30', 2025, 3, N'2025-03', 1),
    (N'2025-03-31', 2025, 3, N'2025-03', 1),
    (N'2025-04-01', 2025, 4, N'2025-04', 2),
    (N'2025-04-02', 2025, 4, N'2025-04', 2),
    (N'2025-04-03', 2025, 4, N'2025-04', 2),
    (N'2025-04-04', 2025, 4, N'2025-04', 2),
    (N'2025-04-05', 2025, 4, N'2025-04', 2),
    (N'2025-04-06', 2025, 4, N'2025-04', 2),
    (N'2025-04-07', 2025, 4, N'2025-04', 2),
    (N'2025-04-08', 2025, 4, N'2025-04', 2),
    (N'2025-04-09', 2025, 4, N'2025-04', 2),
    (N'2025-04-10', 2025, 4, N'2025-04', 2),
    (N'2025-04-11', 2025, 4, N'2025-04', 2),
    (N'2025-04-12', 2025, 4, N'2025-04', 2),
    (N'2025-04-13', 2025, 4, N'2025-04', 2),
    (N'2025-04-14', 2025, 4, N'2025-04', 2),
    (N'2025-04-15', 2025, 4, N'2025-04', 2),
    (N'2025-04-16', 2025, 4, N'2025-04', 2),
    (N'2025-04-17', 2025, 4, N'2025-04', 2),
    (N'2025-04-18', 2025, 4, N'2025-04', 2),
    (N'2025-04-19', 2025, 4, N'2025-04', 2),
    (N'2025-04-20', 2025, 4, N'2025-04', 2),
    (N'2025-04-21', 2025, 4, N'2025-04', 2),
    (N'2025-04-22', 2025, 4, N'2025-04', 2),
    (N'2025-04-23', 2025, 4, N'2025-04', 2),
    (N'2025-04-24', 2025, 4, N'2025-04', 2),
    (N'2025-04-25', 2025, 4, N'2025-04', 2),
    (N'2025-04-26', 2025, 4, N'2025-04', 2),
    (N'2025-04-27', 2025, 4, N'2025-04', 2),
    (N'2025-04-28', 2025, 4, N'2025-04', 2),
    (N'2025-04-29', 2025, 4, N'2025-04', 2),
    (N'2025-04-30', 2025, 4, N'2025-04', 2),
    (N'2025-05-01', 2025, 5, N'2025-05', 2),
    (N'2025-05-02', 2025, 5, N'2025-05', 2),
    (N'2025-05-03', 2025, 5, N'2025-05', 2),
    (N'2025-05-04', 2025, 5, N'2025-05', 2),
    (N'2025-05-05', 2025, 5, N'2025-05', 2),
    (N'2025-05-06', 2025, 5, N'2025-05', 2),
    (N'2025-05-07', 2025, 5, N'2025-05', 2),
    (N'2025-05-08', 2025, 5, N'2025-05', 2),
    (N'2025-05-09', 2025, 5, N'2025-05', 2),
    (N'2025-05-10', 2025, 5, N'2025-05', 2),
    (N'2025-05-11', 2025, 5, N'2025-05', 2),
    (N'2025-05-12', 2025, 5, N'2025-05', 2),
    (N'2025-05-13', 2025, 5, N'2025-05', 2),
    (N'2025-05-14', 2025, 5, N'2025-05', 2),
    (N'2025-05-15', 2025, 5, N'2025-05', 2),
    (N'2025-05-16', 2025, 5, N'2025-05', 2),
    (N'2025-05-17', 2025, 5, N'2025-05', 2),
    (N'2025-05-18', 2025, 5, N'2025-05', 2),
    (N'2025-05-19', 2025, 5, N'2025-05', 2),
    (N'2025-05-20', 2025, 5, N'2025-05', 2),
    (N'2025-05-21', 2025, 5, N'2025-05', 2),
    (N'2025-05-22', 2025, 5, N'2025-05', 2),
    (N'2025-05-23', 2025, 5, N'2025-05', 2),
    (N'2025-05-24', 2025, 5, N'2025-05', 2),
    (N'2025-05-25', 2025, 5, N'2025-05', 2),
    (N'2025-05-26', 2025, 5, N'2025-05', 2),
    (N'2025-05-27', 2025, 5, N'2025-05', 2),
    (N'2025-05-28', 2025, 5, N'2025-05', 2),
    (N'2025-05-29', 2025, 5, N'2025-05', 2),
    (N'2025-05-30', 2025, 5, N'2025-05', 2),
    (N'2025-05-31', 2025, 5, N'2025-05', 2),
    (N'2025-06-01', 2025, 6, N'2025-06', 2),
    (N'2025-06-02', 2025, 6, N'2025-06', 2),
    (N'2025-06-03', 2025, 6, N'2025-06', 2),
    (N'2025-06-04', 2025, 6, N'2025-06', 2),
    (N'2025-06-05', 2025, 6, N'2025-06', 2),
    (N'2025-06-06', 2025, 6, N'2025-06', 2),
    (N'2025-06-07', 2025, 6, N'2025-06', 2),
    (N'2025-06-08', 2025, 6, N'2025-06', 2),
    (N'2025-06-09', 2025, 6, N'2025-06', 2),
    (N'2025-06-10', 2025, 6, N'2025-06', 2),
    (N'2025-06-11', 2025, 6, N'2025-06', 2),
    (N'2025-06-12', 2025, 6, N'2025-06', 2),
    (N'2025-06-13', 2025, 6, N'2025-06', 2),
    (N'2025-06-14', 2025, 6, N'2025-06', 2),
    (N'2025-06-15', 2025, 6, N'2025-06', 2),
    (N'2025-06-16', 2025, 6, N'2025-06', 2),
    (N'2025-06-17', 2025, 6, N'2025-06', 2),
    (N'2025-06-18', 2025, 6, N'2025-06', 2),
    (N'2025-06-19', 2025, 6, N'2025-06', 2),
    (N'2025-06-20', 2025, 6, N'2025-06', 2),
    (N'2025-06-21', 2025, 6, N'2025-06', 2),
    (N'2025-06-22', 2025, 6, N'2025-06', 2),
    (N'2025-06-23', 2025, 6, N'2025-06', 2),
    (N'2025-06-24', 2025, 6, N'2025-06', 2),
    (N'2025-06-25', 2025, 6, N'2025-06', 2),
    (N'2025-06-26', 2025, 6, N'2025-06', 2),
    (N'2025-06-27', 2025, 6, N'2025-06', 2),
    (N'2025-06-28', 2025, 6, N'2025-06', 2),
    (N'2025-06-29', 2025, 6, N'2025-06', 2),
    (N'2025-06-30', 2025, 6, N'2025-06', 2),
    (N'2025-07-01', 2025, 7, N'2025-07', 3),
    (N'2025-07-02', 2025, 7, N'2025-07', 3),
    (N'2025-07-03', 2025, 7, N'2025-07', 3),
    (N'2025-07-04', 2025, 7, N'2025-07', 3),
    (N'2025-07-05', 2025, 7, N'2025-07', 3),
    (N'2025-07-06', 2025, 7, N'2025-07', 3),
    (N'2025-07-07', 2025, 7, N'2025-07', 3),
    (N'2025-07-08', 2025, 7, N'2025-07', 3),
    (N'2025-07-09', 2025, 7, N'2025-07', 3),
    (N'2025-07-10', 2025, 7, N'2025-07', 3),
    (N'2025-07-11', 2025, 7, N'2025-07', 3),
    (N'2025-07-12', 2025, 7, N'2025-07', 3),
    (N'2025-07-13', 2025, 7, N'2025-07', 3),
    (N'2025-07-14', 2025, 7, N'2025-07', 3),
    (N'2025-07-15', 2025, 7, N'2025-07', 3),
    (N'2025-07-16', 2025, 7, N'2025-07', 3),
    (N'2025-07-17', 2025, 7, N'2025-07', 3),
    (N'2025-07-18', 2025, 7, N'2025-07', 3),
    (N'2025-07-19', 2025, 7, N'2025-07', 3),
    (N'2025-07-20', 2025, 7, N'2025-07', 3),
    (N'2025-07-21', 2025, 7, N'2025-07', 3),
    (N'2025-07-22', 2025, 7, N'2025-07', 3),
    (N'2025-07-23', 2025, 7, N'2025-07', 3),
    (N'2025-07-24', 2025, 7, N'2025-07', 3),
    (N'2025-07-25', 2025, 7, N'2025-07', 3),
    (N'2025-07-26', 2025, 7, N'2025-07', 3),
    (N'2025-07-27', 2025, 7, N'2025-07', 3),
    (N'2025-07-28', 2025, 7, N'2025-07', 3),
    (N'2025-07-29', 2025, 7, N'2025-07', 3),
    (N'2025-07-30', 2025, 7, N'2025-07', 3),
    (N'2025-07-31', 2025, 7, N'2025-07', 3),
    (N'2025-08-01', 2025, 8, N'2025-08', 3),
    (N'2025-08-02', 2025, 8, N'2025-08', 3),
    (N'2025-08-03', 2025, 8, N'2025-08', 3),
    (N'2025-08-04', 2025, 8, N'2025-08', 3),
    (N'2025-08-05', 2025, 8, N'2025-08', 3),
    (N'2025-08-06', 2025, 8, N'2025-08', 3),
    (N'2025-08-07', 2025, 8, N'2025-08', 3),
    (N'2025-08-08', 2025, 8, N'2025-08', 3),
    (N'2025-08-09', 2025, 8, N'2025-08', 3),
    (N'2025-08-10', 2025, 8, N'2025-08', 3),
    (N'2025-08-11', 2025, 8, N'2025-08', 3),
    (N'2025-08-12', 2025, 8, N'2025-08', 3),
    (N'2025-08-13', 2025, 8, N'2025-08', 3),
    (N'2025-08-14', 2025, 8, N'2025-08', 3),
    (N'2025-08-15', 2025, 8, N'2025-08', 3),
    (N'2025-08-16', 2025, 8, N'2025-08', 3),
    (N'2025-08-17', 2025, 8, N'2025-08', 3),
    (N'2025-08-18', 2025, 8, N'2025-08', 3),
    (N'2025-08-19', 2025, 8, N'2025-08', 3),
    (N'2025-08-20', 2025, 8, N'2025-08', 3),
    (N'2025-08-21', 2025, 8, N'2025-08', 3),
    (N'2025-08-22', 2025, 8, N'2025-08', 3),
    (N'2025-08-23', 2025, 8, N'2025-08', 3),
    (N'2025-08-24', 2025, 8, N'2025-08', 3),
    (N'2025-08-25', 2025, 8, N'2025-08', 3),
    (N'2025-08-26', 2025, 8, N'2025-08', 3),
    (N'2025-08-27', 2025, 8, N'2025-08', 3),
    (N'2025-08-28', 2025, 8, N'2025-08', 3),
    (N'2025-08-29', 2025, 8, N'2025-08', 3),
    (N'2025-08-30', 2025, 8, N'2025-08', 3),
    (N'2025-08-31', 2025, 8, N'2025-08', 3),
    (N'2025-09-01', 2025, 9, N'2025-09', 3),
    (N'2025-09-02', 2025, 9, N'2025-09', 3),
    (N'2025-09-03', 2025, 9, N'2025-09', 3),
    (N'2025-09-04', 2025, 9, N'2025-09', 3),
    (N'2025-09-05', 2025, 9, N'2025-09', 3),
    (N'2025-09-06', 2025, 9, N'2025-09', 3),
    (N'2025-09-07', 2025, 9, N'2025-09', 3),
    (N'2025-09-08', 2025, 9, N'2025-09', 3),
    (N'2025-09-09', 2025, 9, N'2025-09', 3),
    (N'2025-09-10', 2025, 9, N'2025-09', 3),
    (N'2025-09-11', 2025, 9, N'2025-09', 3),
    (N'2025-09-12', 2025, 9, N'2025-09', 3),
    (N'2025-09-13', 2025, 9, N'2025-09', 3),
    (N'2025-09-14', 2025, 9, N'2025-09', 3),
    (N'2025-09-15', 2025, 9, N'2025-09', 3),
    (N'2025-09-16', 2025, 9, N'2025-09', 3),
    (N'2025-09-17', 2025, 9, N'2025-09', 3),
    (N'2025-09-18', 2025, 9, N'2025-09', 3),
    (N'2025-09-19', 2025, 9, N'2025-09', 3),
    (N'2025-09-20', 2025, 9, N'2025-09', 3),
    (N'2025-09-21', 2025, 9, N'2025-09', 3),
    (N'2025-09-22', 2025, 9, N'2025-09', 3),
    (N'2025-09-23', 2025, 9, N'2025-09', 3),
    (N'2025-09-24', 2025, 9, N'2025-09', 3),
    (N'2025-09-25', 2025, 9, N'2025-09', 3),
    (N'2025-09-26', 2025, 9, N'2025-09', 3),
    (N'2025-09-27', 2025, 9, N'2025-09', 3),
    (N'2025-09-28', 2025, 9, N'2025-09', 3),
    (N'2025-09-29', 2025, 9, N'2025-09', 3),
    (N'2025-09-30', 2025, 9, N'2025-09', 3),
    (N'2025-10-01', 2025, 10, N'2025-10', 4),
    (N'2025-10-02', 2025, 10, N'2025-10', 4),
    (N'2025-10-03', 2025, 10, N'2025-10', 4),
    (N'2025-10-04', 2025, 10, N'2025-10', 4),
    (N'2025-10-05', 2025, 10, N'2025-10', 4),
    (N'2025-10-06', 2025, 10, N'2025-10', 4),
    (N'2025-10-07', 2025, 10, N'2025-10', 4),
    (N'2025-10-08', 2025, 10, N'2025-10', 4),
    (N'2025-10-09', 2025, 10, N'2025-10', 4),
    (N'2025-10-10', 2025, 10, N'2025-10', 4),
    (N'2025-10-11', 2025, 10, N'2025-10', 4),
    (N'2025-10-12', 2025, 10, N'2025-10', 4),
    (N'2025-10-13', 2025, 10, N'2025-10', 4),
    (N'2025-10-14', 2025, 10, N'2025-10', 4),
    (N'2025-10-15', 2025, 10, N'2025-10', 4),
    (N'2025-10-16', 2025, 10, N'2025-10', 4),
    (N'2025-10-17', 2025, 10, N'2025-10', 4),
    (N'2025-10-18', 2025, 10, N'2025-10', 4),
    (N'2025-10-19', 2025, 10, N'2025-10', 4),
    (N'2025-10-20', 2025, 10, N'2025-10', 4),
    (N'2025-10-21', 2025, 10, N'2025-10', 4),
    (N'2025-10-22', 2025, 10, N'2025-10', 4),
    (N'2025-10-23', 2025, 10, N'2025-10', 4),
    (N'2025-10-24', 2025, 10, N'2025-10', 4),
    (N'2025-10-25', 2025, 10, N'2025-10', 4),
    (N'2025-10-26', 2025, 10, N'2025-10', 4),
    (N'2025-10-27', 2025, 10, N'2025-10', 4),
    (N'2025-10-28', 2025, 10, N'2025-10', 4),
    (N'2025-10-29', 2025, 10, N'2025-10', 4),
    (N'2025-10-30', 2025, 10, N'2025-10', 4),
    (N'2025-10-31', 2025, 10, N'2025-10', 4),
    (N'2025-11-01', 2025, 11, N'2025-11', 4),
    (N'2025-11-02', 2025, 11, N'2025-11', 4),
    (N'2025-11-03', 2025, 11, N'2025-11', 4),
    (N'2025-11-04', 2025, 11, N'2025-11', 4),
    (N'2025-11-05', 2025, 11, N'2025-11', 4),
    (N'2025-11-06', 2025, 11, N'2025-11', 4),
    (N'2025-11-07', 2025, 11, N'2025-11', 4),
    (N'2025-11-08', 2025, 11, N'2025-11', 4),
    (N'2025-11-09', 2025, 11, N'2025-11', 4),
    (N'2025-11-10', 2025, 11, N'2025-11', 4),
    (N'2025-11-11', 2025, 11, N'2025-11', 4),
    (N'2025-11-12', 2025, 11, N'2025-11', 4),
    (N'2025-11-13', 2025, 11, N'2025-11', 4),
    (N'2025-11-14', 2025, 11, N'2025-11', 4),
    (N'2025-11-15', 2025, 11, N'2025-11', 4),
    (N'2025-11-16', 2025, 11, N'2025-11', 4),
    (N'2025-11-17', 2025, 11, N'2025-11', 4),
    (N'2025-11-18', 2025, 11, N'2025-11', 4),
    (N'2025-11-19', 2025, 11, N'2025-11', 4),
    (N'2025-11-20', 2025, 11, N'2025-11', 4),
    (N'2025-11-21', 2025, 11, N'2025-11', 4),
    (N'2025-11-22', 2025, 11, N'2025-11', 4),
    (N'2025-11-23', 2025, 11, N'2025-11', 4),
    (N'2025-11-24', 2025, 11, N'2025-11', 4),
    (N'2025-11-25', 2025, 11, N'2025-11', 4),
    (N'2025-11-26', 2025, 11, N'2025-11', 4),
    (N'2025-11-27', 2025, 11, N'2025-11', 4),
    (N'2025-11-28', 2025, 11, N'2025-11', 4),
    (N'2025-11-29', 2025, 11, N'2025-11', 4),
    (N'2025-11-30', 2025, 11, N'2025-11', 4),
    (N'2025-12-01', 2025, 12, N'2025-12', 4),
    (N'2025-12-02', 2025, 12, N'2025-12', 4),
    (N'2025-12-03', 2025, 12, N'2025-12', 4),
    (N'2025-12-04', 2025, 12, N'2025-12', 4),
    (N'2025-12-05', 2025, 12, N'2025-12', 4),
    (N'2025-12-06', 2025, 12, N'2025-12', 4),
    (N'2025-12-07', 2025, 12, N'2025-12', 4),
    (N'2025-12-08', 2025, 12, N'2025-12', 4),
    (N'2025-12-09', 2025, 12, N'2025-12', 4),
    (N'2025-12-10', 2025, 12, N'2025-12', 4),
    (N'2025-12-11', 2025, 12, N'2025-12', 4),
    (N'2025-12-12', 2025, 12, N'2025-12', 4),
    (N'2025-12-13', 2025, 12, N'2025-12', 4),
    (N'2025-12-14', 2025, 12, N'2025-12', 4),
    (N'2025-12-15', 2025, 12, N'2025-12', 4),
    (N'2025-12-16', 2025, 12, N'2025-12', 4),
    (N'2025-12-17', 2025, 12, N'2025-12', 4),
    (N'2025-12-18', 2025, 12, N'2025-12', 4),
    (N'2025-12-19', 2025, 12, N'2025-12', 4),
    (N'2025-12-20', 2025, 12, N'2025-12', 4),
    (N'2025-12-21', 2025, 12, N'2025-12', 4),
    (N'2025-12-22', 2025, 12, N'2025-12', 4),
    (N'2025-12-23', 2025, 12, N'2025-12', 4),
    (N'2025-12-24', 2025, 12, N'2025-12', 4),
    (N'2025-12-25', 2025, 12, N'2025-12', 4),
    (N'2025-12-26', 2025, 12, N'2025-12', 4),
    (N'2025-12-27', 2025, 12, N'2025-12', 4),
    (N'2025-12-28', 2025, 12, N'2025-12', 4),
    (N'2025-12-29', 2025, 12, N'2025-12', 4),
    (N'2025-12-30', 2025, 12, N'2025-12', 4),
    (N'2025-12-31', 2025, 12, N'2025-12', 4),
    (N'2026-01-01', 2026, 1, N'2026-01', 1),
    (N'2026-01-02', 2026, 1, N'2026-01', 1),
    (N'2026-01-03', 2026, 1, N'2026-01', 1),
    (N'2026-01-04', 2026, 1, N'2026-01', 1),
    (N'2026-01-05', 2026, 1, N'2026-01', 1),
    (N'2026-01-06', 2026, 1, N'2026-01', 1),
    (N'2026-01-07', 2026, 1, N'2026-01', 1),
    (N'2026-01-08', 2026, 1, N'2026-01', 1),
    (N'2026-01-09', 2026, 1, N'2026-01', 1),
    (N'2026-01-10', 2026, 1, N'2026-01', 1),
    (N'2026-01-11', 2026, 1, N'2026-01', 1),
    (N'2026-01-12', 2026, 1, N'2026-01', 1),
    (N'2026-01-13', 2026, 1, N'2026-01', 1),
    (N'2026-01-14', 2026, 1, N'2026-01', 1),
    (N'2026-01-15', 2026, 1, N'2026-01', 1),
    (N'2026-01-16', 2026, 1, N'2026-01', 1),
    (N'2026-01-17', 2026, 1, N'2026-01', 1),
    (N'2026-01-18', 2026, 1, N'2026-01', 1),
    (N'2026-01-19', 2026, 1, N'2026-01', 1),
    (N'2026-01-20', 2026, 1, N'2026-01', 1),
    (N'2026-01-21', 2026, 1, N'2026-01', 1),
    (N'2026-01-22', 2026, 1, N'2026-01', 1),
    (N'2026-01-23', 2026, 1, N'2026-01', 1),
    (N'2026-01-24', 2026, 1, N'2026-01', 1),
    (N'2026-01-25', 2026, 1, N'2026-01', 1),
    (N'2026-01-26', 2026, 1, N'2026-01', 1),
    (N'2026-01-27', 2026, 1, N'2026-01', 1),
    (N'2026-01-28', 2026, 1, N'2026-01', 1),
    (N'2026-01-29', 2026, 1, N'2026-01', 1),
    (N'2026-01-30', 2026, 1, N'2026-01', 1),
    (N'2026-01-31', 2026, 1, N'2026-01', 1);

CREATE TABLE [dw].[dim_region] (
    region_id BIGINT NOT NULL PRIMARY KEY,
    region_name NVARCHAR(250) NOT NULL
);

INSERT INTO [dw].[dim_region] (region_id, region_name)
SELECT id, name FROM [src].[region];

CREATE TABLE [dw].[dim_customer] (
    customer_id BIGINT NOT NULL PRIMARY KEY,
    region_id BIGINT NOT NULL,
    market_name NVARCHAR(250) NOT NULL,
    customer_type NVARCHAR(250) NOT NULL,
    FOREIGN KEY (region_id) REFERENCES [dw].[dim_region] (region_id)
);

INSERT INTO [dw].[dim_customer] (customer_id, region_id, market_name, customer_type)
SELECT c.id, m.region_id, m.name, t.name
FROM [src].[customer] c
JOIN [src].[market] m ON m.id = c.market_id
JOIN [src].[customer_type] t ON t.id = c.customer_type_id;

CREATE TABLE [dw].[dim_plan] (
    plan_id BIGINT NOT NULL PRIMARY KEY,
    plan_name NVARCHAR(250) NOT NULL,
    service_tier NVARCHAR(250) NOT NULL,
    download_mbps BIGINT NOT NULL
);

INSERT INTO [dw].[dim_plan] (plan_id, plan_name, service_tier, download_mbps)
SELECT p.id, p.name, t.name, p.download_mbps
FROM [src].[plan] p JOIN [src].[service_tier] t ON t.id = p.service_tier_id;

CREATE TABLE [dw].[dim_channel] (
    channel_id BIGINT NOT NULL PRIMARY KEY,
    channel_name NVARCHAR(250) NOT NULL
);

INSERT INTO [dw].[dim_channel] (channel_id, channel_name)
SELECT id, name FROM [src].[sales_channel];

CREATE TABLE [dw].[dim_priority] (
    priority_id BIGINT NOT NULL PRIMARY KEY,
    priority_name NVARCHAR(250) NOT NULL,
    target_minutes BIGINT NOT NULL
);

INSERT INTO [dw].[dim_priority] (priority_id, priority_name, target_minutes)
SELECT id, name, CASE code WHEN 'LOW' THEN 240 WHEN 'NORMAL' THEN 180 WHEN 'HIGH' THEN 90 ELSE 45 END
FROM [src].[ticket_priority];

CREATE TABLE [dw].[fact_sale_line] (
    line_id BIGINT NOT NULL PRIMARY KEY,
    order_id BIGINT NOT NULL,
    date_key DATE NOT NULL,
    customer_id BIGINT NOT NULL,
    region_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    channel_id BIGINT NOT NULL,
    order_status NVARCHAR(250) NOT NULL,
    quantity BIGINT NOT NULL,
    gross_cents BIGINT NOT NULL,
    discount_cents BIGINT NOT NULL,
    net_cents BIGINT NOT NULL,
    FOREIGN KEY (date_key) REFERENCES [dw].[dim_date] (date_key),
    FOREIGN KEY (customer_id) REFERENCES [dw].[dim_customer] (customer_id),
    FOREIGN KEY (region_id) REFERENCES [dw].[dim_region] (region_id),
    FOREIGN KEY (plan_id) REFERENCES [dw].[dim_plan] (plan_id),
    FOREIGN KEY (channel_id) REFERENCES [dw].[dim_channel] (channel_id)
);

WITH discounts AS (
    SELECT sales_order_line_id, SUM(discount_cents) AS cents
    FROM [src].[order_discount] GROUP BY sales_order_line_id
)
INSERT INTO [dw].[fact_sale_line] (line_id, order_id, date_key, customer_id, region_id, plan_id, channel_id, order_status, quantity, gross_cents, discount_cents, net_cents)
SELECT l.id, o.id, o.order_date, o.customer_id, c.region_id, l.plan_id, o.sales_channel_id,
       s.name, l.quantity, l.quantity * l.unit_cents, COALESCE(d.cents, 0),
       l.quantity * l.unit_cents - COALESCE(d.cents, 0)
FROM [src].[sales_order_line] l
JOIN [src].[sales_order] o ON o.id = l.sales_order_id
JOIN [src].[order_status] s ON s.id = o.order_status_id
JOIN [dw].[dim_customer] c ON c.customer_id = o.customer_id
LEFT JOIN discounts d ON d.sales_order_line_id = l.id;

CREATE TABLE [dw].[fact_invoice] (
    invoice_id BIGINT NOT NULL PRIMARY KEY,
    date_key DATE NOT NULL,
    customer_id BIGINT NOT NULL,
    region_id BIGINT NOT NULL,
    plan_id BIGINT NOT NULL,
    invoice_status NVARCHAR(250) NOT NULL,
    subtotal_cents BIGINT NOT NULL,
    tax_cents BIGINT NOT NULL,
    gross_cents BIGINT NOT NULL,
    applied_cents BIGINT NOT NULL,
    credit_cents BIGINT NOT NULL,
    outstanding_cents BIGINT NOT NULL,
    FOREIGN KEY (date_key) REFERENCES [dw].[dim_date] (date_key),
    FOREIGN KEY (customer_id) REFERENCES [dw].[dim_customer] (customer_id),
    FOREIGN KEY (region_id) REFERENCES [dw].[dim_region] (region_id),
    FOREIGN KEY (plan_id) REFERENCES [dw].[dim_plan] (plan_id)
);

WITH lines AS (
    SELECT invoice_id, SUM(subtotal_cents) AS subtotal_cents, SUM(tax_cents) AS tax_cents
    FROM [src].[invoice_line] GROUP BY invoice_id
), payments AS (
    SELECT invoice_id, SUM(applied_cents) AS cents FROM [src].[payment_allocation] GROUP BY invoice_id
), credits AS (
    SELECT invoice_id, SUM(credit_cents) AS cents FROM [src].[credit_memo] GROUP BY invoice_id
)
INSERT INTO [dw].[fact_invoice] (invoice_id, date_key, customer_id, region_id, plan_id, invoice_status, subtotal_cents, tax_cents, gross_cents, applied_cents, credit_cents, outstanding_cents)
SELECT i.id, i.invoice_date, i.customer_id, c.region_id, s.plan_id, st.name,
       l.subtotal_cents, l.tax_cents, l.subtotal_cents + l.tax_cents,
       COALESCE(p.cents, 0), COALESCE(cr.cents, 0),
       l.subtotal_cents + l.tax_cents - COALESCE(p.cents, 0) - COALESCE(cr.cents, 0)
FROM [src].[invoice] i
JOIN lines l ON l.invoice_id = i.id
JOIN [src].[subscription] s ON s.id = i.subscription_id
JOIN [src].[invoice_status] st ON st.id = i.invoice_status_id
JOIN [dw].[dim_customer] c ON c.customer_id = i.customer_id
LEFT JOIN payments p ON p.invoice_id = i.id
LEFT JOIN credits cr ON cr.invoice_id = i.id;

CREATE TABLE [dw].[fact_ticket] (
    ticket_id BIGINT NOT NULL PRIMARY KEY,
    date_key DATE NOT NULL,
    customer_id BIGINT NOT NULL,
    region_id BIGINT NOT NULL,
    priority_id BIGINT NOT NULL,
    category NVARCHAR(250) NOT NULL,
    resolved BIGINT NOT NULL,
    resolution_minutes BIGINT NULL,
    met_target BIGINT NULL,
    satisfaction_score DECIMAL(20,2) NULL,
    FOREIGN KEY (date_key) REFERENCES [dw].[dim_date] (date_key),
    FOREIGN KEY (customer_id) REFERENCES [dw].[dim_customer] (customer_id),
    FOREIGN KEY (region_id) REFERENCES [dw].[dim_region] (region_id),
    FOREIGN KEY (priority_id) REFERENCES [dw].[dim_priority] (priority_id)
);

WITH ratings AS (
    SELECT support_ticket_id, AVG(CAST(score AS DECIMAL(8,2)) * 1.0) AS score
    FROM [src].[satisfaction_response] GROUP BY support_ticket_id
)
INSERT INTO [dw].[fact_ticket] (ticket_id, date_key, customer_id, region_id, priority_id, category, resolved, resolution_minutes, met_target, satisfaction_score)
SELECT t.id, t.opened_date, t.customer_id, c.region_id, t.ticket_priority_id, cat.name,
       CASE WHEN st.code = 'RESOLVED' THEN 1 ELSE 0 END, t.resolution_minutes,
       CASE WHEN st.code <> 'RESOLVED' THEN NULL WHEN t.resolution_minutes <= p.target_minutes THEN 1 ELSE 0 END,
       r.score
FROM [src].[support_ticket] t
JOIN [src].[ticket_status] st ON st.id = t.ticket_status_id
JOIN [src].[ticket_category] cat ON cat.id = t.ticket_category_id
JOIN [dw].[dim_customer] c ON c.customer_id = t.customer_id
JOIN [dw].[dim_priority] p ON p.priority_id = t.ticket_priority_id
LEFT JOIN ratings r ON r.support_ticket_id = t.id;

CREATE TABLE [dw].[fact_outage] (
    outage_id BIGINT NOT NULL PRIMARY KEY,
    date_key DATE NOT NULL,
    region_id BIGINT NOT NULL,
    network_node_id BIGINT NOT NULL,
    cause NVARCHAR(250) NOT NULL,
    planned BIGINT NOT NULL,
    duration_minutes BIGINT NOT NULL,
    affected_customers BIGINT NOT NULL,
    customer_minutes BIGINT NOT NULL,
    FOREIGN KEY (date_key) REFERENCES [dw].[dim_date] (date_key),
    FOREIGN KEY (region_id) REFERENCES [dw].[dim_region] (region_id)
);

WITH impacts AS (
    SELECT service_outage_id, COUNT(DISTINCT customer_id) AS customers,
           SUM(affected_minutes) AS minutes
    FROM [src].[outage_impact] GROUP BY service_outage_id
)
INSERT INTO [dw].[fact_outage] (outage_id, date_key, region_id, network_node_id, cause, planned, duration_minutes, affected_customers, customer_minutes)
SELECT o.id, o.start_date, m.region_id, n.id, c.name, o.planned, o.duration_minutes,
       COALESCE(i.customers, 0), COALESCE(i.minutes, 0)
FROM [src].[service_outage] o
JOIN [src].[outage_cause] c ON c.id = o.outage_cause_id
JOIN [src].[network_node] n ON n.id = o.network_node_id
JOIN [src].[site] s ON s.id = n.site_id
JOIN [src].[market] m ON m.id = s.market_id
LEFT JOIN impacts i ON i.service_outage_id = o.id;

COMMIT TRANSACTION;
