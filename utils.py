from urllib.parse import quote_plus
from datetime import date,datetime

class BaseSettings:
    POSTGRES_DB:str="paylens_github"
    POSTGRES_HOST:str="localhost"
    POSTGRES_USER:str="postgres"
    POSTGRES_PORT:str="5432"
    POSTGRES_PASSWORD:str="Paypal@123"

    @property
    def database_url(self) ->str:
        password=quote_plus(self.POSTGRES_PASSWORD)
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{password}"
            f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )
    
source=BaseSettings()
print(source.database_url)