from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.views.decorators.http import require_http_methods

from accounts.forms import LoginForm, ProfileForm, RegisterForm
from config.security import limit_auth_concurrency, login_rate_limit, rate_limit


@require_http_methods(["GET", "POST"])
@rate_limit("register")
@limit_auth_concurrency
def register(request):
    if request.user.is_authenticated:
        return redirect("catalog:product_list")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
        except IntegrityError:
            # A concurrent sign-up took the email between validation and insert.
            # Same generic answer as the form check; nothing is logged with the email.
            form.add_error("email", "No se pudo crear la cuenta con ese email.")
        else:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            messages.success(request, "Cuenta creada. ¡Bienvenido!")
            return redirect("catalog:product_list")
    return render(request, "accounts/register.html", {"form": form})


@method_decorator(login_rate_limit, name="dispatch")
class RateLimitedLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True


class PostOnlyLogoutView(LogoutView):
    http_method_names = ["post", "options"]


@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Dirección guardada.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})
