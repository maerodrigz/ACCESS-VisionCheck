"""Single-row global watermark presentation settings."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.watermark_constants import PLACEMENT_BOTTOM_RIGHT


class WatermarkSettings(Base):
    __tablename__ = "watermark_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    placement: Mapped[str] = mapped_column(
        String(30), nullable=False, default=PLACEMENT_BOTTOM_RIGHT
    )
    logo_diameter_px: Mapped[int] = mapped_column(Integer, nullable=False, default=96)
    spacing_px: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    margin_px: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    opacity: Mapped[float] = mapped_column(Float, nullable=False, default=0.92)
    show_circle_border: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    circle_background: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    updater = relationship("User", foreign_keys=[updated_by])
