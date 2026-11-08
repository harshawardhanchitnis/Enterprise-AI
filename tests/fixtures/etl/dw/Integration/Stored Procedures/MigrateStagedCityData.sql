CREATE PROCEDURE Integration.MigrateStagedCityData
WITH EXECUTE AS OWNER
AS
BEGIN
    SET NOCOUNT ON;

    WITH RowsToCloseOff
    AS
    (
        SELECT c.[WWI City ID] FROM Integration.City_Staging AS c
    )
    UPDATE c
        SET c.[City] = N'closed'
    FROM Dimension.City AS c
    INNER JOIN RowsToCloseOff AS rtco
    ON c.[WWI City ID] = rtco.[WWI City ID];

    INSERT Dimension.City ([City Key], [WWI City ID], City)
    SELECT [WWI City ID], [WWI City ID], City
    FROM Integration.City_Staging;

    RETURN 0;
END;
