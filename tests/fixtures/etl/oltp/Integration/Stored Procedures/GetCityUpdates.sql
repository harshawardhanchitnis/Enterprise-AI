CREATE PROCEDURE Integration.GetCityUpdates
@LastCutoff datetime2(7)
WITH EXECUTE AS OWNER
AS
BEGIN
    SET NOCOUNT ON;

    CREATE TABLE #CityChanges ([WWI City ID] int, City nvarchar(50));

    DECLARE @CityID int;
    DECLARE CityList CURSOR FAST_FORWARD READ_ONLY
    FOR
    SELECT c.CityID FROM [Application].Cities AS c WHERE c.CityID > 0;

    OPEN CityList;
    FETCH NEXT FROM CityList INTO @CityID;
    CLOSE CityList;
    DEALLOCATE CityList;

    INSERT #CityChanges ([WWI City ID], City)
    SELECT c.CityID, c.CityName FROM Application.Cities AS c; -- a comment: FROM Not.ATable

    SELECT [WWI City ID], City FROM #CityChanges;

    DROP TABLE #CityChanges;
    RETURN 0;
END;
