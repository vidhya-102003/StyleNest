import re
from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from .models import Address


class RegisterForm(forms.ModelForm):
    first_name = forms.CharField(
        label='Full Name',
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={'placeholder': 'Full Name'}),
    )
    email = forms.EmailField(
        label='Email Address',
        required=True,
        widget=forms.EmailInput(attrs={'placeholder': 'Email Address'}),
    )
    password = forms.CharField(
        label='Password',
        required=True,
        strip=False,
        widget=forms.PasswordInput(attrs={'placeholder': 'Password'}),
    )
    confirm_password = forms.CharField(
        label='Confirm Password',
        required=True,
        strip=False,
        widget=forms.PasswordInput(attrs={'placeholder': 'Confirm Password'}),
    )

    class Meta:
        model = User
        fields = ('first_name', 'email')

    def clean_first_name(self):
        name = (self.cleaned_data.get('first_name') or '').strip()
        if len(name) < 2:
            raise forms.ValidationError('Please enter your full name (at least 2 characters).')
        return name

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists.')
        return email

    def clean_password(self):
        password = self.cleaned_data.get('password') or ''
        temp_user = User(
            first_name=self.cleaned_data.get('first_name', '').strip(),
            email=self.cleaned_data.get('email', '').strip().lower(),
        )
        password_validation.validate_password(password, user=temp_user)
        return password

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get('confirm_password')
        if password and confirm_password and password != confirm_password:
            self.add_error('confirm_password', 'Passwords do not match. Please re-enter.')
        elif password and not confirm_password and 'confirm_password' not in self.errors:
            self.add_error('confirm_password', 'Please confirm your password.')
        return cleaned_data

    @staticmethod
    def _generate_unique_username(email):
        local = email.split('@')[0]
        base = re.sub(r'[^a-zA-Z0-9._+-]', '', local)[:120] or 'stylenest_user'
        candidate = base
        counter = 1
        while User.objects.filter(username__iexact=candidate).exists():
            suffix = f'_{counter}'
            candidate = f'{base[:150 - len(suffix)]}{suffix}'
            counter += 1
        return candidate

    def save(self, commit=True):
        user = super().save(commit=False)
        full_name = self.cleaned_data['first_name'].strip()
        parts = full_name.split(None, 1)
        user.first_name = parts[0] if parts else full_name
        user.last_name = parts[1] if len(parts) > 1 else ''
        email = self.cleaned_data['email'].strip().lower()
        user.email = email
        user.username = self._generate_unique_username(email)
        user.set_password(self.cleaned_data['password'])
        if commit:
            user.save()
        return user


class ProfileForm(forms.ModelForm):
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'email')
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'First name'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'Last name'}),
            'email': forms.EmailInput(attrs={'class': 'form-control p-3', 'placeholder': 'you@example.com'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].widget.attrs.update({
            'class': 'form-control p-3',
            'placeholder': 'you@example.com',
        })

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        qs = User.objects.filter(email__iexact=email)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('That email is already used by another account.')
        return email


class AddressForm(forms.ModelForm):
    class Meta:
        model = Address
        fields = ('label', 'full_name', 'phone', 'street', 'landmark', 'city', 'state', 'pincode', 'is_default')
        widgets = {
            'label': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'Home / Work / Studio'}),
            'full_name': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'Recipient full name'}),
            'phone': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': '+91 XXXXX XXXXX'}),
            'street': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'House no, Building, Street'}),
            'landmark': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'Landmark (optional)'}),
            'city': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'City'}),
            'state': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'State'}),
            'pincode': forms.TextInput(attrs={'class': 'form-control p-3', 'placeholder': 'PIN Code'}),
            'is_default': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }
