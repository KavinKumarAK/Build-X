import logging
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.core.mail import EmailMessage, send_mail
from django.conf import settings
from django.contrib.auth.models import User
from django.template.loader import render_to_string

from registration.models import Registration
from event.models import Contest, Event

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Registration)
def send_contest_email(sender, instance, created, **kwargs):
    """Notify student upon registering for a contest or event."""
    if created and instance.Email_id:
        try:
            body = render_to_string(
                'ctrl_alt_code.html',
                {
                    'name': instance.Name,
                    'cname': instance.Event_Name,
                    'link': instance.contest_link or '/contests/',
                }
            )
            mail = EmailMessage(
                subject=f"TCE {instance.Event_Name} Registration Confirmation",
                body=body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[instance.Email_id],
            )
            mail.content_subtype = "html"
            mail.send(fail_silently=True)
        except Exception as e:
            logger.warning(f"Could not send contest registration confirmation email to {instance.Email_id}: {e}")


@receiver(post_save, sender=Contest)
def send_new_contest_email(sender, instance, created, **kwargs):
    """Notify students when a new contest is created and published."""
    if created and instance.Contest_State:
        user_list = [p.email for p in User.objects.exclude(email='').filter(is_active=True)]
        if user_list:
            try:
                body = render_to_string(
                    'new_contest_mail.html',
                    {
                        'cname': instance.Contest_Name,
                        'link': instance.Contest_Link or '/contests/',
                        'date': instance.Contest_Date,
                    }
                )
                email = EmailMessage(
                    subject=f"New Coding Contest: {instance.Contest_Name} | Algo Geeks Club",
                    body=body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    bcc=user_list,
                )
                email.content_subtype = "html"
                email.send(fail_silently=True)
            except Exception as e:
                logger.warning(f"Could not broadcast new contest announcement email: {e}")


@receiver(post_save, sender=Event)
def send_new_event_email(sender, instance, created, **kwargs):
    """Notify students when a new event/workshop is created and published."""
    if created and instance.Event_State:
        user_list = [p.email for p in User.objects.exclude(email='').filter(is_active=True)]
        if user_list:
            try:
                body = render_to_string(
                    'new_event_mail.html',
                    {
                        'cname': instance.Event_Name,
                        'mode_label': instance.get_event_mode_display(),
                        'link': instance.registration_gform_url or '/events/',
                        'date': instance.Event_Date,
                        'time_range': instance.formatted_time_range,
                        'venue': '' if instance.is_online else instance.venue,
                        'additional_details': instance.additional_details,
                    }
                )
                email = EmailMessage(
                    subject=f"New Workshop: {instance.Event_Name} | Algo Geeks Club",
                    body=body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    bcc=user_list,
                )
                email.content_subtype = "html"
                email.send(fail_silently=True)
            except Exception as e:
                logger.warning(f"Could not broadcast new event announcement email: {e}")


@receiver(post_save, sender=User)
def send_welcome_email(sender, instance, created, **kwargs):
    """Send welcome email when a student registers a new account."""
    if created and instance.email:
        try:
            body = render_to_string(
                'verified_template.html',
                {
                    'name': instance.get_full_name() or instance.get_username(),
                    'username': instance.get_username(),
                }
            )
            send_mail(
                subject='Welcome to Algo Geeks Club!',
                message=body,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[instance.email],
                fail_silently=True,
            )
        except Exception as e:
            logger.warning(f"Could not send welcome email to {instance.email}: {e}")