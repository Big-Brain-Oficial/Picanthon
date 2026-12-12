from django import forms

from orders.models import COUPON_CODE_MAX_LENGTH, MAX_ITEM_QUANTITY, MIN_ITEM_QUANTITY
from orders.services import MAX_CARD_INPUT_LENGTH


class CartItemForm(forms.Form):
    product_id = forms.IntegerField(min_value=1, max_value=2**63 - 1, widget=forms.HiddenInput)
    quantity = forms.IntegerField(
        label="Cantidad", min_value=MIN_ITEM_QUANTITY, max_value=MAX_ITEM_QUANTITY, initial=1
    )


class CartRemoveForm(forms.Form):
    product_id = forms.IntegerField(min_value=1, max_value=2**63 - 1, widget=forms.HiddenInput)


class CouponForm(forms.Form):
    code = forms.CharField(label="Código de cupón", max_length=COUPON_CODE_MAX_LENGTH, required=False)


class PaymentForm(forms.Form):
    card_number = forms.CharField(
        label="Número de tarjeta",
        max_length=MAX_CARD_INPUT_LENGTH,
        widget=forms.TextInput(attrs={"autocomplete": "off", "inputmode": "numeric", "placeholder": "4242 4242 4242 4242"}),
    )
