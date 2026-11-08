CREATE TABLE [Application].[Cities] (
    [CityID]       INT           NOT NULL,
    [CityName]     NVARCHAR (50) NOT NULL,
    [Population]   BIGINT        MASKED WITH (FUNCTION = 'default()') NULL,
    CONSTRAINT [PK_Application_Cities] PRIMARY KEY CLUSTERED ([CityID] ASC)
);
GO
CREATE NONCLUSTERED INDEX [IX_Cities_CityName] ON [Application].[Cities]([CityName] ASC);
GO
EXECUTE sp_addextendedproperty @name = N'Description', @value = 'Cities that customers and suppliers are located in', @level0type = N'SCHEMA', @level0name = 'Application', @level1type = N'TABLE', @level1name = 'Cities';
GO
EXECUTE sp_addextendedproperty @name = N'Description', @value = 'Formal name of the city', @level0type = N'SCHEMA', @level0name = 'Application', @level1type = N'TABLE', @level1name = 'Cities', @level2type = N'COLUMN', @level2name = 'CityName';
