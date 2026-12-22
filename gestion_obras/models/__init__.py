from . import gestion_obra_contrato
from . import gestion_obra_presupuesto
from . import gestion_obra_modificacion
from . import crm_presupuesto
from . import sales_presupuesto
from . import product
from . import project_task
from . import pagos
from . import consolidacion_requisicion   # T0135
from . import interceptor_presupuestal_analitica   # T0121
from . import purchase   # T0121 + T0135: purchase.order y su línea (después de consolidacion_requisicion)
from . import consolidacion_expediente   # T0135 -> T0136
from . import res_config   # T0145: umbral de aprobación de Dirección en Compras > Ajustes
from . import model_contrarecibo
from . import presupuesto_admin   # T0139: Presupuesto Administrativo anual
