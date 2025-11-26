from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from datetime import datetime
import os

class InvoicePDFGenerator:
    def __init__(self, filename):
        self.filename = filename
        self.doc = SimpleDocTemplate(filename, pagesize=letter)
        self.styles = getSampleStyleSheet()
        self.story = []

        # Custom styles
        self.title_style = ParagraphStyle(
            'CustomTitle',
            parent=self.styles['Heading1'],
            fontSize=24,
            textColor=colors.HexColor('#667eea'),
            spaceAfter=30,
            alignment=TA_CENTER
        )

        self.heading_style = ParagraphStyle(
            'CustomHeading',
            parent=self.styles['Heading2'],
            fontSize=14,
            textColor=colors.HexColor('#667eea'),
            spaceAfter=12
        )

    def add_header(self, company_name="Utility360"):
        """Add invoice header"""
        header = Paragraph(f"<b>{company_name}</b>", self.title_style)
        self.story.append(header)
        self.story.append(Spacer(1, 0.2*inch))

    def add_invoice_info(self, invoice_data):
        """Add invoice information section"""
        # Invoice details
        invoice_info = [
            ['Invoice Number:', invoice_data['invoice_number']],
            ['Invoice Date:', invoice_data['invoice_date'].strftime('%B %d, %Y')],
            ['Due Date:', invoice_data['due_date'].strftime('%B %d, %Y')],
            ['Status:', invoice_data['status'].upper()]
        ]

        # Tenant details
        tenant_info = [
            ['Bill To:', ''],
            ['Name:', invoice_data['tenant_name']],
            ['Unit:', invoice_data.get('unit_number', 'N/A')],
            ['Property:', invoice_data.get('property_name', 'N/A')]
        ]

        # Create two-column layout
        data = []
        for i in range(max(len(invoice_info), len(tenant_info))):
            row = []
            if i < len(invoice_info):
                row.extend(invoice_info[i])
            else:
                row.extend(['', ''])
            row.append('')  # Spacer
            if i < len(tenant_info):
                row.extend(tenant_info[i])
            else:
                row.extend(['', ''])
            data.append(row)

        table = Table(data, colWidths=[1.5*inch, 2*inch, 0.5*inch, 1.5*inch, 2*inch])
        table.setStyle(TableStyle([
            ('FONT', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONT', (3, 0), (3, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('TEXTCOLOR', (0, 0), (0, -1), colors.HexColor('#667eea')),
            ('TEXTCOLOR', (3, 0), (3, -1), colors.HexColor('#667eea')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ]))

        self.story.append(table)
        self.story.append(Spacer(1, 0.3*inch))

    def add_line_items(self, line_items):
        """Add invoice line items table"""
        # Header
        header = Paragraph("<b>Invoice Details</b>", self.heading_style)
        self.story.append(header)

        # Table data
        data = [['Description', 'Consumption', 'Rate (KES)', 'Amount (KES)']]

        for item in line_items:
            data.append([
                item['description'],
                f"{item['consumption']:.2f} units",
                f"{item['rate']:.2f}",
                f"{item['amount']:.2f}"
            ])

        # Create table
        table = Table(data, colWidths=[3*inch, 1.5*inch, 1.5*inch, 1.5*inch])
        table.setStyle(TableStyle([
            # Header
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#667eea')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 11),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),

            # Body
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('TOPPADDING', (0, 1), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 8),

            # Grid
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))

        self.story.append(table)
        self.story.append(Spacer(1, 0.2*inch))

    def add_totals(self, subtotal, tax, total, balance):
        """Add totals section"""
        data = [
            ['Subtotal:', f'KES {subtotal:.2f}'],
            ['Tax (16%):', f'KES {tax:.2f}'],
            ['Total Amount:', f'KES {total:.2f}'],
            ['Balance Due:', f'KES {balance:.2f}']
        ]

        table = Table(data, colWidths=[5.5*inch, 2*inch])
        table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 11),
            ('TEXTCOLOR', (0, -1), (-1, -1), colors.HexColor('#dc3545')),
            ('FONTSIZE', (0, -1), (-1, -1), 13),
            ('LINEABOVE', (0, -1), (-1, -1), 2, colors.HexColor('#667eea')),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
        ]))

        self.story.append(table)
        self.story.append(Spacer(1, 0.3*inch))

    def add_footer(self):
        """Add invoice footer"""
        footer_text = """
        <para align=center>
        <font size=9 color="#666666">
        <b>Thank you for your business!</b><br/>
        For any queries, please contact us at support@utility360.com<br/>
        Payment is due within 30 days from invoice date.
        </font>
        </para>
        """
        footer = Paragraph(footer_text, self.styles['Normal'])
        self.story.append(Spacer(1, 0.2*inch))
        self.story.append(footer)

    def generate(self):
        """Generate the PDF"""
        self.doc.build(self.story)

def generate_invoice_pdf(invoice_data, tenant_data, property_data, filename):
    """Generate invoice PDF with all data"""
    # Enhance invoice data with tenant and property info
    invoice_data['tenant_name'] = tenant_data.get('full_name', 'N/A')
    invoice_data['unit_number'] = tenant_data.get('unit_number', 'N/A')
    invoice_data['property_name'] = property_data.get('property_name', 'N/A') if property_data else 'N/A'

    # Create PDF
    pdf = InvoicePDFGenerator(filename)
    pdf.add_header()
    pdf.add_invoice_info(invoice_data)
    pdf.add_line_items(invoice_data['line_items'])
    pdf.add_totals(
        invoice_data['subtotal'],
        invoice_data['tax_amount'],
        invoice_data['total_amount'],
        invoice_data['balance']
    )
    pdf.add_footer()
    pdf.generate()

    return filename