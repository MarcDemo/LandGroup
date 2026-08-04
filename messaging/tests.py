from django.test import TestCase
from django.urls import reverse

from groupcore.models import MemberProfile
from .models import Message, MessageRecipient


class MessagingResponsiveViewsTests(TestCase):
    def setUp(self):
        self.sender = MemberProfile.objects.create_user(
            username='sender', password='pw', first_name='Sam', last_name='Sender'
        )
        self.recipient = MemberProfile.objects.create_user(
            username='recipient', password='pw', first_name='Rita', last_name='Reader'
        )
        self.second_recipient = MemberProfile.objects.create_user(
            username='second', password='pw', first_name='Alex', last_name='Member'
        )
        self.message = Message.objects.create(
            sender=self.sender,
            subject='Weekly meeting update',
            body='The meeting will begin at ten.',
        )
        MessageRecipient.objects.create(message=self.message, recipient=self.recipient)
        MessageRecipient.objects.create(
            message=self.message, recipient=self.second_recipient, is_read=True
        )

    def test_inbox_uses_mobile_message_list_and_marks_detail_read(self):
        self.client.force_login(self.recipient)

        inbox = self.client.get(reverse('inbox'))
        self.assertContains(inbox, 'class="card message-list"')
        self.assertContains(inbox, 'class="message-row is-unread"')
        self.assertContains(inbox, self.message.body)
        self.assertNotContains(inbox, 'role="alert"')

        detail = self.client.get(reverse('message_detail', args=[self.message.pk]))
        self.assertContains(detail, 'class="card message-detail-card"')
        self.assertTrue(
            MessageRecipient.objects.get(
                message=self.message, recipient=self.recipient
            ).is_read
        )

    def test_sent_view_renders_all_recipients_without_desktop_table(self):
        self.client.force_login(self.sender)

        response = self.client.get(reverse('sent_messages'))

        self.assertContains(response, 'Rita Reader')
        self.assertContains(response, 'Alex Member')
        self.assertContains(response, 'class="message-row"')
        self.assertNotContains(response, '<table')
        self.assertNotContains(response, 'role="alert"')

    def test_compose_uses_responsive_message_form(self):
        self.client.force_login(self.sender)

        response = self.client.get(reverse('send_message'))

        self.assertContains(response, 'class="message-form"')
        self.assertContains(response, 'class="messaging-tabs"')
        self.assertContains(response, 'Rita Reader')
