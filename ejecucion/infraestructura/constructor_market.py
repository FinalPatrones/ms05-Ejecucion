from .constructor_solicitud import ConstructorSolicitud


class ConstructorMarket(ConstructorSolicitud):
    tipo_externo = 'market'

    def validar(self, orden):
        """MARKET no exige un precio adicional en el adaptador existente."""

    def campos(self, orden):
        return {}
