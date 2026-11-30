from src.domain.entities import MovimientoInventario
from src.ports.outbound.inventory_repository_port import InventoryRepositoryPort

class ManageStockUseCase:
    def __init__(self, inventory_repository: InventoryRepositoryPort):
        self.inventory_repository = inventory_repository

    def registrar_movimiento(
        self, 
        producto_id: int, 
        lote_id: int, 
        usuario_id: str, 
        tipo_movimiento: str, 
        motivo_movimiento: str,
        cantidad: float, 
        detalles: dict = None
    ) -> MovimientoInventario:
        """
        Orquesta la regla de negocio para registrar un movimiento de inventario.
        Valida que la cantidad sea positiva y que el tipo de movimiento sea correcto.
        """
        if cantidad <= 0:
            raise ValueError("La cantidad del movimiento debe ser mayor a cero.")
        
        tipo_limpio = tipo_movimiento.upper()
        if tipo_limpio not in ["ENTRADA", "SALIDA", "AJUSTE"]:
            raise ValueError("Tipo de movimiento inválido. Debe ser ENTRADA, SALIDA o AJUSTE.")
        
        motivo_limpio = motivo_movimiento.upper()

        movimiento = MovimientoInventario(
            id=None,
            producto_id=producto_id,
            lote_id=lote_id,
            usuario_id=usuario_id,
            tipo_movimiento=tipo_limpio,
            motivo_movimiento=motivo_limpio,
            cantidad=cantidad,
            detalles=detalles
        )

        return self.inventory_repository.registrar_movimiento(movimiento)
