"""Optional organization logos selected for a documentation request watermark."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class DocumentationRequestWatermarkLogo(Base):
    __tablename__ = "documentation_request_watermark_logos"
    __table_args__ = (
        UniqueConstraint("request_id", "logo_id", name="uq_request_watermark_logo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("documentation_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    logo_id: Mapped[int] = mapped_column(
        ForeignKey("watermark_logos.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    request = relationship("DocumentationRequest", back_populates="watermark_logos")
    logo = relationship("WatermarkLogo")
