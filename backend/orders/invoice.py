from io import BytesIO
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_RIGHT, TA_CENTER


def _money(value):
    return f"Rs. {value:,.2f}"


def generate_order_invoice_pdf(order):
    """Return a BytesIO containing a formatted PDF invoice for the given Order."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"StyleNest Invoice #{order.pk}",
    )

    accent = colors.HexColor('#5C1A2B')
    dark = colors.HexColor('#24171A')
    muted = colors.HexColor('#7A6368')
    light_bg = colors.HexColor('#FAF0EE')

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'BrandTitle', parent=styles['Heading1'],
        fontName='Helvetica-Bold', fontSize=24, textColor=dark, spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        'Subtitle', parent=styles['Normal'],
        fontName='Helvetica', fontSize=9, textColor=muted, letterSpacing=1.2,
    )
    label_style = ParagraphStyle(
        'Label', parent=styles['Normal'],
        fontName='Helvetica-Bold', fontSize=8, textColor=muted, spaceAfter=3,
    )
    body_style = ParagraphStyle(
        'Body', parent=styles['Normal'],
        fontName='Helvetica', fontSize=9.5, textColor=dark, leading=13,
    )
    right_style = ParagraphStyle(
        'Right', parent=body_style, alignment=TA_RIGHT,
    )
    footer_style = ParagraphStyle(
        'Footer', parent=styles['Normal'],
        fontName='Helvetica', fontSize=8, textColor=muted, alignment=TA_CENTER,
    )

    elements = []

    # Header band
    header_table = Table(
        [
            [
                Paragraph('STYLE<font color="#5C1A2B">NEST</font>', title_style),
                Paragraph(
                    f'<b>TAX INVOICE</b><br/>'
                    f'<font size="9" color="#666666">INVOICE #: SN-{order.pk:05d}</font><br/>'
                    f'<font size="9" color="#666666">DATE: {order.created_at.strftime("%b %d, %Y")}</font>',
                    right_style,
                ),
            ]
        ],
        colWidths=[100 * mm, 74 * mm],
    )
    header_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, 0), 2.5, accent),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
    ]))
    elements.append(header_table)
    elements.append(Spacer(1, 6 * mm))

    # Billing / Shipping / Payment info
    customer_name = order.user.get_full_name() or order.user.username
    address_html = order.address.replace('\n', '<br/>')
    payment_status = 'PAID' if order.paid else 'PAYMENT DUE (COD)'
    payment_lines = [
        f'<b>Method:</b> {order.payment_method}',
        f'<b>Status:</b> {payment_status}',
        f'<b>Order Status:</b> {order.get_status_display().upper()}',
    ]
    if order.razorpay_payment_id:
        payment_lines.append(f'<b>Payment ID:</b> {order.razorpay_payment_id}')
    if order.tracking_number:
        payment_lines.append(f'<b>Tracking #:</b> {order.tracking_number}')
    if order.refund_status != 'none':
        payment_lines.append(f'<b>Refund:</b> {order.get_refund_status_display().upper()}')

    info_table = Table(
        [
            [
                Paragraph('BILLED &amp; SHIPPED TO', label_style),
                Paragraph('ORDER &amp; PAYMENT DETAILS', label_style),
            ],
            [
                Paragraph(
                    f'<b>{customer_name}</b><br/>{address_html}<br/>Phone: {order.phone}'
                    + (f'<br/>Email: {order.user.email}' if order.user.email else ''),
                    body_style,
                ),
                Paragraph('<br/>'.join(payment_lines), body_style),
            ],
        ],
        colWidths=[92 * mm, 82 * mm],
    )
    info_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 0), (-1, -1), light_bg),
        ('BOX', (0, 0), (-1, -1), 1, dark),
        ('LINEBEFORE', (1, 0), (1, -1), 0.75, colors.HexColor('#DDDDDD')),
        ('TOPPADDING', (0, 0), (-1, 0), 8),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 2),
        ('TOPPADDING', (0, 1), (-1, 1), 2),
        ('BOTTOMPADDING', (0, 1), (-1, 1), 10),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('RIGHTPADDING', (0, 0), (-1, -1), 10),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 8 * mm))

    # Items Table
    rows = [['ITEM', 'VARIANT', 'QTY', 'UNIT PRICE', 'TOTAL']]
    for item in order.items.select_related('product', 'variant'):
        variant_parts = []
        if item.size and item.size != 'OS':
            variant_parts.append(item.size)
        elif item.size == 'OS':
            variant_parts.append('One Size')
        if item.color:
            variant_parts.append(item.color)
        variant_str = ' / '.join(variant_parts) if variant_parts else '-'
        rows.append([
            item.product.name,
            variant_str,
            str(item.quantity),
            _money(item.price),
            _money(item.subtotal()),
        ])

    items_table = Table(
        rows,
        colWidths=[74 * mm, 30 * mm, 16 * mm, 27 * mm, 27 * mm],
        repeatRows=1,
    )
    items_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), dark),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 8.5),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('ALIGN', (2, 0), (2, -1), 'CENTER'),
        ('ALIGN', (3, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, light_bg]),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
        ('BOX', (0, 0), (-1, -1), 1, dark),
    ]))
    elements.append(items_table)
    elements.append(Spacer(1, 5 * mm))

    # Totals summary
    subtotal_val = order.subtotal if order.subtotal and order.subtotal > 0 else (order.total_price + order.discount_amount - order.shipping_fee)
    totals_rows = [['', 'Subtotal', _money(subtotal_val)]]
    if order.discount_amount and order.discount_amount > 0:
        coupon_label = f'Discount ({order.coupon.code})' if order.coupon else 'Discount'
        totals_rows.append(['', coupon_label, f'- {_money(order.discount_amount)}'])
    shipping_label = 'FREE' if not order.shipping_fee or order.shipping_fee == 0 else _money(order.shipping_fee)
    totals_rows.append(['', 'Shipping', shipping_label])
    totals_rows.append(['', 'GRAND TOTAL', _money(order.total_price)])

    grand_row_idx = len(totals_rows) - 1
    totals_table = Table(
        totals_rows,
        colWidths=[96 * mm, 44 * mm, 34 * mm],
    )
    totals_table.setStyle(TableStyle([
        ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ('FONTNAME', (1, 0), (-1, grand_row_idx - 1), 'Helvetica'),
        ('FONTSIZE', (1, 0), (-1, grand_row_idx - 1), 9.5),
        ('FONTNAME', (1, grand_row_idx), (-1, grand_row_idx), 'Helvetica-Bold'),
        ('FONTSIZE', (1, grand_row_idx), (-1, grand_row_idx), 11),
        ('TEXTCOLOR', (2, grand_row_idx), (2, grand_row_idx), accent),
        ('LINEABOVE', (1, grand_row_idx), (-1, grand_row_idx), 1.5, dark),
        ('TOPPADDING', (1, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (1, 0), (-1, -1), 5),
    ]))
    elements.append(totals_table)

    if order.cancel_reason:
        elements.append(Spacer(1, 6 * mm))
        elements.append(Paragraph(f'<b>Cancellation Reason:</b> {order.cancel_reason}', body_style))
    if order.return_reason:
        elements.append(Spacer(1, 4 * mm))
        elements.append(Paragraph(f'<b>Return Reason:</b> {order.return_reason}', body_style))

    elements.append(Spacer(1, 14 * mm))
    elements.append(Paragraph(
        'Thank you for shopping with STYLENEST — Stay Bold, Stay Unstoppable.<br/>'
        'This is a computer-generated invoice and does not require a signature.',
        footer_style,
    ))

    doc.build(elements)
    buffer.seek(0)
    return buffer
