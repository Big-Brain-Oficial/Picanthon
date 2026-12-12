from django import forms
from django.contrib.auth.forms import AuthenticationForm, BaseUserCreationForm

from accounts.models import User, normalize_email_address


class RegisterForm(BaseUserCreationForm):
    """Public sign-up: only email and password. Never privilege fields."""

    class Meta:
        model = User
        fields = ("email",)
        labels = {"email": "Email"}

    def clean_email(self):
        email = normalize_email_address(self.cleaned_data.get("email"))
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("No se pudo crear la cuenta con ese email.")
        return email


class LoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email", widget=forms.EmailInput(attrs={"autofocus": True}))


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("shipping_address",)
        labels = {"shipping_address": "Dirección de envío"}
        widgets = {"shipping_address": forms.Textarea(attrs={"rows": 3})}
