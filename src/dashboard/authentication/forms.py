from django.contrib.auth import authenticate
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from django.contrib.auth.models import User

from authentication import login_limit


class EmailAuthenticationForm(AuthenticationForm):
    def __init__(self, request=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = _("Email")

    def clean(self):
        email = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")

        user = User.objects.filter(email__iexact=email).first()

        if not user:
            raise self.get_invalid_login_error()
        if login_limit.is_blocked("user", user.pk):
            raise ValidationError(_(login_limit.BLOCKED_MESSAGE), code="blocked")
        if email and password:
            self.user_cache = authenticate(
                self.request, username=user.username, password=password
            )
            if self.user_cache is None:
                raise self.get_invalid_login_error()
            else:
                self.confirm_login_allowed(self.user_cache)

        return self.cleaned_data


class OwnPasswordForm(PasswordChangeForm):
    """The wrong old passwords count as failed logins: they cannot be guessed here."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].label = gettext_lazy("Mot de passe actuel")
        self.fields["new_password1"].help_text = gettext_lazy(
            "Au moins 8 caractères, pas uniquement des chiffres."
        )
        self.fields["new_password2"].help_text = ""

    def clean_old_password(self):
        if login_limit.is_blocked("user", self.user.pk):
            raise ValidationError(_(login_limit.BLOCKED_MESSAGE), code="blocked")
        try:
            password = super().clean_old_password()
        except ValidationError:
            login_limit.add_failure("user", self.user.pk)
            raise
        login_limit.reset("user", self.user.pk)
        return password
