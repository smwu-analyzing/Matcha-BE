from pydantic import BaseModel, Field


class PlaceLocationResponse(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class PlaceSearchItemResponse(BaseModel):
    id: str
    name: str
    category_name: str | None
    phone: str | None
    address: str
    road_address: str | None
    location: PlaceLocationResponse
    place_url: str | None


class PlaceSearchMetaResponse(BaseModel):
    total_count: int = Field(ge=0)
    pageable_count: int = Field(ge=0)
    is_end: bool
    page: int = Field(ge=1, le=45)
    size: int = Field(ge=1, le=15)


class PlaceSearchResponse(BaseModel):
    items: list[PlaceSearchItemResponse]
    meta: PlaceSearchMetaResponse
