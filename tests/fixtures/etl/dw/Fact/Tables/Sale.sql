CREATE TABLE [Fact].[Sale] (
    [Sale Key]  BIGINT          NOT NULL,
    [City Key]  INT             NOT NULL,
    [Profit]    DECIMAL (18, 2) NOT NULL,
    CONSTRAINT [PK_Fact_Sale] PRIMARY KEY NONCLUSTERED ([Sale Key] ASC, [City Key] ASC) ON [PS_Date] ([City Key]),
    CONSTRAINT [FK_Fact_Sale_City_Key_Dimension_City] FOREIGN KEY ([City Key]) REFERENCES [Dimension].[City] ([City Key]),
    INDEX [CCX_Fact_Sale] CLUSTERED COLUMNSTORE
);
