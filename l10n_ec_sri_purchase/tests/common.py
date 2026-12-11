"""Fixtures: supplier vouchers (XML) addressed to the SRI-enabled test company."""

from datetime import date

from odoo.addons.l10n_ec_sri.tests.common import COMPANY_RUC, WithholdCommon
from sri_ec.access_key import build_access_key

SUPPLIER_RUC = "1760999920001"  # exists as a partner in WithholdCommon
NEW_SUPPLIER_RUC = "1799000209001"  # unknown to the database
ISSUE_DATE = date(2026, 10, 12)

DETAIL = """
    <detalle>
      <codigoPrincipal>{code}</codigoPrincipal>
      <descripcion>{description}</descripcion>
      <cantidad>{quantity}</cantidad>
      <precioUnitario>{unit_price}</precioUnitario>
      <descuento>{discount}</descuento>
      <precioTotalSinImpuesto>{subtotal}</precioTotalSinImpuesto>
      <impuestos>
        <impuesto>
          <codigo>{tax_code}</codigo>
          <codigoPorcentaje>{percentage_code}</codigoPorcentaje>
          <tarifa>{rate}</tarifa>
          <baseImponible>{subtotal}</baseImponible>
          <valor>{tax}</valor>
        </impuesto>
      </impuestos>
    </detalle>"""

INVOICE = """<?xml version="1.0" encoding="UTF-8"?>
<factura id="comprobante" version="1.1.0">
  <infoTributaria>
    <ambiente>1</ambiente><tipoEmision>1</tipoEmision>
    <razonSocial>{issuer_name}</razonSocial>
    <ruc>{issuer_ruc}</ruc><claveAcceso>{key}</claveAcceso><codDoc>01</codDoc>
    <estab>001</estab><ptoEmi>002</ptoEmi><secuencial>{sequential:09d}</secuencial>
    <dirMatriz>Calle Falsa 456, Quito</dirMatriz>
  </infoTributaria>
  <infoFactura>
    <fechaEmision>12/10/2026</fechaEmision>
    <dirEstablecimiento>Calle Inventada 12-34, Quito</dirEstablecimiento>
    <obligadoContabilidad>SI</obligadoContabilidad>
    <tipoIdentificacionComprador>04</tipoIdentificacionComprador>
    <razonSocialComprador>COMPRADOR DE PRUEBA S.A.</razonSocialComprador>
    <identificacionComprador>{buyer}</identificacionComprador>
    <totalSinImpuestos>150.00</totalSinImpuestos>
    <totalDescuento>10.00</totalDescuento>
    <totalConImpuestos>
      <totalImpuesto>
        <codigo>{tax_code}</codigo><codigoPorcentaje>{percentage_code}</codigoPorcentaje>
        <baseImponible>150.00</baseImponible><valor>{tax_total}</valor>
      </totalImpuesto>
    </totalConImpuestos>
    <propina>0.00</propina>
    <importeTotal>{total}</importeTotal>
    <moneda>DOLAR</moneda>
  </infoFactura>
  <detalles>{details}
  </detalles>
</factura>
"""

CREDIT_NOTE = """<?xml version="1.0" encoding="UTF-8"?>
<notaCredito id="comprobante" version="1.1.0">
  <infoTributaria>
    <ambiente>1</ambiente><tipoEmision>1</tipoEmision>
    <razonSocial>Proveedora de Pruebas S.A.</razonSocial>
    <ruc>{issuer_ruc}</ruc><claveAcceso>{key}</claveAcceso><codDoc>04</codDoc>
    <estab>001</estab><ptoEmi>002</ptoEmi><secuencial>{sequential:09d}</secuencial>
    <dirMatriz>Calle Falsa 456, Quito</dirMatriz>
  </infoTributaria>
  <infoNotaCredito>
    <fechaEmision>12/10/2026</fechaEmision>
    <tipoIdentificacionComprador>04</tipoIdentificacionComprador>
    <razonSocialComprador>COMPRADOR DE PRUEBA S.A.</razonSocialComprador>
    <identificacionComprador>{buyer}</identificacionComprador>
    <obligadoContabilidad>SI</obligadoContabilidad>
    <codDocModificado>01</codDocModificado>
    <numDocModificado>{modified}</numDocModificado>
    <fechaEmisionDocSustento>10/10/2026</fechaEmisionDocSustento>
    <totalSinImpuestos>100.00</totalSinImpuestos>
    <valorModificacion>115.00</valorModificacion>
    <moneda>DOLAR</moneda>
    <totalConImpuestos>
      <totalImpuesto>
        <codigo>2</codigo><codigoPorcentaje>4</codigoPorcentaje>
        <baseImponible>100.00</baseImponible><valor>15.00</valor>
      </totalImpuesto>
    </totalConImpuestos>
    <motivo>Devolucion de mercaderia</motivo>
  </infoNotaCredito>
  <detalles>
    <detalle>
      <codigoInterno>ITEM-1</codigoInterno>
      <descripcion>Insumo de oficina 1</descripcion>
      <cantidad>2.00</cantidad><precioUnitario>50.00</precioUnitario>
      <descuento>0.00</descuento><precioTotalSinImpuesto>100.00</precioTotalSinImpuesto>
      <impuestos>
        <impuesto>
          <codigo>2</codigo><codigoPorcentaje>4</codigoPorcentaje><tarifa>15.00</tarifa>
          <baseImponible>100.00</baseImponible><valor>15.00</valor>
        </impuesto>
      </impuestos>
    </detalle>
  </detalles>
</notaCredito>
"""

DEBIT_NOTE = """<?xml version="1.0" encoding="UTF-8"?>
<notaDebito id="comprobante" version="1.0.0">
  <infoTributaria>
    <ambiente>1</ambiente><tipoEmision>1</tipoEmision>
    <razonSocial>Proveedora de Pruebas S.A.</razonSocial>
    <ruc>{issuer_ruc}</ruc><claveAcceso>{key}</claveAcceso><codDoc>05</codDoc>
    <estab>001</estab><ptoEmi>002</ptoEmi><secuencial>{sequential:09d}</secuencial>
    <dirMatriz>Calle Falsa 456, Quito</dirMatriz>
  </infoTributaria>
  <infoNotaDebito>
    <fechaEmision>12/10/2026</fechaEmision>
    <tipoIdentificacionComprador>04</tipoIdentificacionComprador>
    <razonSocialComprador>COMPRADOR DE PRUEBA S.A.</razonSocialComprador>
    <identificacionComprador>{buyer}</identificacionComprador>
    <obligadoContabilidad>SI</obligadoContabilidad>
    <codDocModificado>01</codDocModificado>
    <numDocModificado>001-002-000000012</numDocModificado>
    <fechaEmisionDocSustento>10/10/2026</fechaEmisionDocSustento>
    <totalSinImpuestos>15.00</totalSinImpuestos>
    <impuestos>
      <impuesto>
        <codigo>2</codigo><codigoPorcentaje>4</codigoPorcentaje><tarifa>15.00</tarifa>
        <baseImponible>15.00</baseImponible><valor>2.25</valor>
      </impuesto>
    </impuestos>
    <valorTotal>17.25</valorTotal>
  </infoNotaDebito>
  <motivos>
    <motivo><razon>Interes por mora</razon><valor>10.00</valor></motivo>
    <motivo><razon>Gastos de cobranza</razon><valor>5.00</valor></motivo>
  </motivos>
</notaDebito>
"""


def make_key(sequential, issuer_ruc=SUPPLIER_RUC, doc_type="01"):
    return build_access_key(
        ISSUE_DATE, doc_type, issuer_ruc, "1", "001", "002", sequential, "12345678"
    )


def invoice_xml(
    sequential=12,
    *,
    issuer_ruc=SUPPLIER_RUC,
    issuer_name="Proveedora de Pruebas S.A.",
    buyer=COMPANY_RUC,
    tax_code="2",
    percentage_code="4",
    total="172.50",
):
    """A factura with two lines (50 x 2 with 10.00 off, 20 x 3): 150.00 + IVA 22.50."""
    details = DETAIL.format(
        code="ITEM-1", description="Insumo de oficina 1", quantity="2.00",
        unit_price="50.00", discount="10.00", subtotal="90.00", tax_code=tax_code,
        percentage_code=percentage_code, rate="15.00", tax="13.50",
    ) + DETAIL.format(
        code="ITEM-2", description="Insumo de oficina 2", quantity="3.00",
        unit_price="20.00", discount="0.00", subtotal="60.00", tax_code=tax_code,
        percentage_code=percentage_code, rate="15.00", tax="9.00",
    )  # fmt: skip
    key = make_key(sequential, issuer_ruc)
    xml = INVOICE.format(
        issuer_name=issuer_name, issuer_ruc=issuer_ruc, key=key, sequential=sequential,
        buyer=buyer, tax_code=tax_code, percentage_code=percentage_code,
        tax_total="22.50", total=total, details=details,
    )  # fmt: skip
    return key, xml


def credit_note_xml(sequential=4, modified="001-002-000000012", buyer=COMPANY_RUC):
    key = make_key(sequential, SUPPLIER_RUC, "04")
    xml = CREDIT_NOTE.format(
        issuer_ruc=SUPPLIER_RUC, key=key, sequential=sequential, modified=modified,
        buyer=buyer,
    )  # fmt: skip
    return key, xml


def debit_note_xml(sequential=5, buyer=COMPANY_RUC):
    """A nota de débito with two reasons (10.00 + 5.00) and 2.25 IVA: total 17.25."""
    key = make_key(sequential, SUPPLIER_RUC, "05")
    xml = DEBIT_NOTE.format(
        issuer_ruc=SUPPLIER_RUC, key=key, sequential=sequential, buyer=buyer
    )  # fmt: skip
    return key, xml


class ReceivedCommon(WithholdCommon):
    """An SRI company whose fake SRI can serve supplier vouchers by access key."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Received = cls.env["l10n_ec.sri.received.document"]

    def register(self, key, xml, authorized=True):
        self.fake.register_voucher(key, xml, authorized=authorized)

    def receive(self, xml_items=(), keys=()):
        return self.Received._receive(self.company, xml_items, keys)

    def import_invoice(self, **kwargs):
        key, xml = invoice_xml(**kwargs)
        self.register(key, xml)
        (outcome,) = self.receive([("factura.xml", xml.encode())])
        return outcome
