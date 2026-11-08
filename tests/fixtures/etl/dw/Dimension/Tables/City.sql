CREATE TABLE [Dimension].[City] (
    [City Key]    INT           NOT NULL,
    [WWI City ID] INT           NOT NULL,
    [City]        NVARCHAR (50) NOT NULL,
    CONSTRAINT [PK_Dimension_City] PRIMARY KEY CLUSTERED ([City Key] ASC)
);
