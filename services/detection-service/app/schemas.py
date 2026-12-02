from pydantic import BaseModel, Field
from typing import Optional

class FlowFeatures(BaseModel):
    """
    Признаки сетевого потока, которые приходят от адаптера (CICFlowMeter).
    Названия полей должны ТОЧНО совпадать с теми, что в feature_cols.txt.
    """
    # Эти 24 признака мы отобрали при обучении (белый список).
    # Pydantic будет валидировать типы (float), а если поле не пришло — подставит 0.0.
    
    flow_duration: float = Field(0.0, alias="Flow Duration")
    tot_fwd_pkts: float = Field(0.0, alias="Tot Fwd Pkts")
    tot_bwd_pkts: float = Field(0.0, alias="Tot Bwd Pkts")
    totlen_fwd_pkts: float = Field(0.0, alias="TotLen Fwd Pkts")
    totlen_bwd_pkts: float = Field(0.0, alias="TotLen Bwd Pkts")
    fwd_pkt_len_max: float = Field(0.0, alias="Fwd Pkt Len Max")
    fwd_pkt_len_min: float = Field(0.0, alias="Fwd Pkt Len Min")
    fwd_pkt_len_mean: float = Field(0.0, alias="Fwd Pkt Len Mean")
    fwd_pkt_len_std: float = Field(0.0, alias="Fwd Pkt Len Std")
    bwd_pkt_len_max: float = Field(0.0, alias="Bwd Pkt Len Max")
    bwd_pkt_len_min: float = Field(0.0, alias="Bwd Pkt Len Min")
    bwd_pkt_len_mean: float = Field(0.0, alias="Bwd Pkt Len Mean")
    bwd_pkt_len_std: float = Field(0.0, alias="Bwd Pkt Len Std")
    pkt_len_min: float = Field(0.0, alias="Pkt Len Min")
    pkt_len_max: float = Field(0.0, alias="Pkt Len Max")
    pkt_len_mean: float = Field(0.0, alias="Pkt Len Mean")
    pkt_len_std: float = Field(0.0, alias="Pkt Len Std")
    pkt_size_avg: float = Field(0.0, alias="Pkt Size Avg")
    fwd_seg_size_avg: float = Field(0.0, alias="Fwd Seg Size Avg")
    bwd_seg_size_avg: float = Field(0.0, alias="Bwd Seg Size Avg")
    fwd_header_len: float = Field(0.0, alias="Fwd Header Len")
    bwd_header_len: float = Field(0.0, alias="Bwd Header Len")
    down_up_ratio: float = Field(0.0, alias="Down/Up Ratio")
    fwd_act_data_pkts: float = Field(0.0, alias="Fwd Act Data Pkts")

    class Config:
        populate_by_name = True  # Разрешаем передавать как alias, так и имя поля


class AlertResponse(BaseModel):
    """Ответ сервиса детекции."""
    label: int              # 0 - benign, 1 - attack
    confidence: float       # уверенность модели (0.0 - 1.0)
    message: str            # текстовое описание