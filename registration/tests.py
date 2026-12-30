import os
import io
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth.models import User, Group
from django.conf import settings
from pypdf import PdfReader

from .models import Registration, Certification
from .views import generate_unique_cert_no, generate_certificate_pdf
from event.models import Contest, Event


class StudentAuthenticationWorkflowTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.signup_url = reverse('signup')
        self.signin_url = reverse('signin')
        self.dashboard_url = reverse('dashboard')

    def test_student_registration_success_with_college_email(self):
        """Verify student registration succeeds with valid college domain."""
        payload = {
            'username': 'Rahul_20C101',
            'email': 'rahul_20c101@student.tce.edu',
            'first_name': 'Rahul',
            'last_name': 'S',
            'department': 'Computer Science and Engineering',
            'batch': '2020-2024',
            'password1': 'TcePassword123!',
            'password2': 'TcePassword123!',
        }
        response = self.client.post(self.signup_url, data=payload)
        # Should redirect to dashboard on successful auto-login
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.dashboard_url)

        # User is in database
        user = User.objects.get(username__iexact='Rahul_20C101')
        self.assertTrue(user.check_password('TcePassword123!'))

        # Group is created
        group_name = "Computer Science and Engineering (2020-2024)"
        self.assertTrue(user.groups.filter(name=group_name).exists())

    def test_student_registration_rejects_non_college_email(self):
        """Verify registration rejects unauthorized domains when college domain is enforced."""
        payload = {
            'username': 'Outsider_99X999',
            'email': 'outsider@gmail.com',
            'first_name': 'Outsider',
            'last_name': 'User',
            'department': 'Information Technology',
            'batch': '2021-2025',
            'password1': 'SomeSecretPass123!',
            'password2': 'SomeSecretPass123!',
        }
        response = self.client.post(self.signup_url, data=payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username__iexact='Outsider_99X999').exists())
        self.assertTrue('form' in response.context)
        self.assertIn('email', response.context['form'].errors)

    def test_case_insensitive_login(self):
        """Verify CaseInsensitiveModelBackend handles case variations in username."""
        User.objects.create_user(
            username='SARAVANAN_21C145',
            email='saravanan@student.tce.edu',
            password='MySecurePassword2026!'
        )
        # Try login with lowercase username
        response = self.client.post(self.signin_url, {
            'username': 'saravanan_21c145',
            'password': 'MySecurePassword2026!'
        })
        self.assertEqual(response.status_code, 302)
        # Dashboard should now be accessible
        dash_response = self.client.get(self.dashboard_url)
        self.assertEqual(dash_response.status_code, 200)

    def test_dashboard_requires_authentication(self):
        """Unauthenticated user visiting dashboard is redirected to sign-in."""
        response = self.client.get(self.dashboard_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/sign-in/', response.url)


class ContestRegistrationAndFeedbackTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.contest = Contest.objects.create(
            Contest_Name='February Coding Contest',
            Contest_Link='https://www.hackerrank.com/feb-tce-2026',
            Contest_State=True
        )

    def test_contest_registration_and_duplicate_prevention(self):
        """Verify registration is recorded and duplicates are prevented."""
        url = reverse('Contest_Registration')
        payload = {
            'Name': 'Karthik Raja',
            'Reg_No': '20C120',
            'Email_id': 'karthik@student.tce.edu',
            'Phone_No': '9876543210',
            'Hacker_Rank_Username': 'karthik_tce',
            'Department': 'Computer Science and Engineering',
            'Event_Name': 'February Coding Contest',
        }
        response = self.client.post(url, data=payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Registration.objects.filter(Reg_No='20C120', Event_Name='February Coding Contest').count(), 1)

        # Attempt duplicate registration
        response2 = self.client.post(url, data=payload)
        self.assertEqual(response2.status_code, 302)
        # Still only 1 record
        self.assertEqual(Registration.objects.filter(Reg_No='20C120', Event_Name='February Coding Contest').count(), 1)

    def test_contest_feedback_submission(self):
        """Verify feedback updates problem count, feedback text, and takeaways."""
        reg = Registration.objects.create(
            Name='Ananya',
            Reg_No='21C102',
            Email_id='ananya@student.tce.edu',
            Event_Name='February Coding Contest',
            Attendance=True
        )
        url = reverse('contest_feedback')
        payload = {
            'Reg_No': '21C102',
            'Event_Name': 'February Coding Contest',
            'problem_solved': 4,
            'Feedback': 'Challenging dynamic programming problem!',
            'Suggestions': 'More time for graph problems next time.'
        }
        response = self.client.post(url, data=payload)
        self.assertEqual(response.status_code, 302)
        reg.refresh_from_db()
        self.assertEqual(reg.problem_solved, 4)
        self.assertEqual(reg.Feedback, 'Challenging dynamic programming problem!')


class CertificateGenerationAndVerificationTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.contest = Contest.objects.create(
            Contest_Name='February Coding Contest',
            Contest_Link='https://www.hackerrank.com/feb-tce-2026',
            Contest_State=True
        )
        self.eligible_reg = Registration.objects.create(
            Name='Priya Sundar',
            Reg_No='20C150',
            Email_id='priya@student.tce.edu',
            Event_Name='February Coding Contest',
            Attendance=True,
            Certificate_No='TCE-CC-2026-PRIYA1'
        )
        self.ineligible_reg = Registration.objects.create(
            Name='Deva',
            Reg_No='20C151',
            Email_id='deva@student.tce.edu',
            Event_Name='February Coding Contest',
            Attendance=False
        )

    def test_generate_certificate_pdf_creates_valid_pdf(self):
        """Verify generate_certificate_pdf outputs landscape Algo Geeks Club PDF with stamped details."""
        pdf_bytes = generate_certificate_pdf(self.eligible_reg)
        self.assertTrue(pdf_bytes.startswith(b'%PDF-'))

        # Inspect generated PDF pages using pypdf
        reader = PdfReader(io.BytesIO(pdf_bytes))
        self.assertEqual(len(reader.pages), 1)
        page = reader.pages[0]
        self.assertGreater(float(page.mediabox.width), float(page.mediabox.height))

        text = page.extract_text()
        self.assertIn('TCE Algo Geeks Club', text)
        self.assertNotIn('TCE Coders Club', text)
        self.assertIn('Priya Sundar', text)
        self.assertIn('February Coding Contest', text)
        self.assertIn('TCE-CC-2026-PRIYA1', text)
        self.assertIn('20C150', text)
        self.assertIn('Dr. Raja Lavanya', text)
        self.assertIn('Faculty Coordinator', text)
        self.assertIn('Dr. S. Mercy Shalinie', text)
        self.assertIn('HoD, Dept. of CSE', text)

    def test_generate_achievement_certificate_pdf_for_all_ranks(self):
        """Verify Achievement PDF stamps Certificate of Achievement, rank, signatures, and medal image."""
        for rank, expected_label in ((1, '1st Place'), (2, '2nd Place'), (3, '3rd Place')):
            self.eligible_reg.achievement_rank = rank
            self.eligible_reg.achievement_certificate_no = f'TCE-ACH-2026-RANK0{rank}'
            self.eligible_reg.save()

            pdf_bytes = generate_certificate_pdf(self.eligible_reg, cert_type='achievement')
            self.assertTrue(pdf_bytes.startswith(b'%PDF-'))

            reader = PdfReader(io.BytesIO(pdf_bytes))
            self.assertEqual(len(reader.pages), 1)
            page = reader.pages[0]
            text = page.extract_text()
            self.assertIn('Certificate of Achievement', text)
            self.assertIn(expected_label, text)
            self.assertIn('Priya Sundar', text)
            self.assertIn('February Coding Contest', text)
            self.assertIn(f'TCE-ACH-2026-RANK0{rank}', text)
            self.assertIn('Dr. Raja Lavanya', text)
            self.assertIn('Faculty Coordinator', text)
            self.assertIn('Dr. S. Mercy Shalinie', text)
            self.assertIn('HoD, Dept. of CSE', text)
            self.assertTrue(len(page.images) >= 1)

        with self.assertRaises(ValueError):
            generate_certificate_pdf(self.ineligible_reg, cert_type='achievement')

    def test_ineligible_student_cannot_download_certificate(self):
        """Verify students without Attendance=True cannot obtain certificates and are redirected with warning."""
        url = reverse('certificate')
        response = self.client.post(url, {
            'Reg_No': '20C151',
            'Event_Name': 'February Coding Contest'
        }, follow=True)
        # Should redirect to certificate page and show warning message, NOT return PDF
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.get('Content-Type'), 'application/pdf')
        self.assertContains(response, 'Your certificate is not available')

    def test_eligible_student_certificate_lookup_downloads_pdf(self):
        """Verify eligible student lookup returns PDF attachment."""
        url = reverse('certificate')
        response = self.client.post(url, {
            'Reg_No': '20C150',
            'Event_Name': 'February Coding Contest'
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get('Content-Type'), 'application/pdf')
        self.assertIn('attachment', response.get('Content-Disposition', ''))

    def test_public_certificate_verification_valid_and_invalid(self):
        """Verify public verification reveals authentic badge for valid ID and error for invalid ID."""
        # Valid ID
        valid_url = reverse('verify_certificate', args=['TCE-CC-2026-PRIYA1'])
        response = self.client.get(valid_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'OFFICIAL CERTIFICATE VERIFIED')
        self.assertContains(response, 'Priya Sundar')
        self.assertContains(response, '20C***')  # masked roll number

        # Invalid ID
        invalid_url = reverse('verify_certificate', args=['TCE-CC-FAKE-999999'])
        invalid_res = self.client.get(invalid_url)
        self.assertEqual(invalid_res.status_code, 200)
        self.assertContains(invalid_res, 'Certificate Not Found')

    def test_private_download_authorization(self):
        """Verify student cannot download another student's certificate directly via download view."""
        user_attacker = User.objects.create_user(
            username='HACKER_99X001',
            email='hacker@student.tce.edu',
            password='Password123!'
        )
        self.client.login(username='HACKER_99X001', password='Password123!')
        download_url = reverse('download_certificate_by_id', args=[self.eligible_reg.id])
        response = self.client.get(download_url)
        # Should redirect to dashboard with unauthorized error message
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard'))

    def test_achievement_certificate_lookup_dashboard_and_verification(self):
        """Verify winners automatically receive Achievement certificates without duplicate Participation certs."""
        self.eligible_reg.achievement_rank = 1
        self.eligible_reg.achievement_certificate_no = 'TCE-ACH-2026-PRIYA1'
        self.eligible_reg.save()

        # Public lookup without certificate_type automatically serves winner's Achievement PDF
        ach_res = self.client.post(reverse('certificate'), {
            'Reg_No': '20C150',
            'Event_Name': 'February Coding Contest',
        })
        self.assertEqual(ach_res.status_code, 200)
        self.assertEqual(ach_res.get('Content-Type'), 'application/pdf')
        ach_reader = PdfReader(io.BytesIO(ach_res.content))
        ach_text = ach_reader.pages[0].extract_text()
        self.assertIn('Certificate of Achievement', ach_text)
        self.assertIn('1st Place', ach_text)

        # Eligible regular participant without winner rank gets friendly warning on explicit Achievement request
        non_winner = Registration.objects.create(
            Name='Kavya',
            Reg_No='20C152',
            Email_id='kavya@student.tce.edu',
            Event_Name='February Coding Contest',
            Attendance=True,
        )
        warn_res = self.client.post(reverse('certificate'), {
            'Reg_No': '20C152',
            'Event_Name': 'February Coding Contest',
            'certificate_type': 'achievement',
        }, follow=True)
        self.assertEqual(warn_res.status_code, 200)
        self.assertContains(warn_res, 'No winner Achievement rank')

        # Dashboard displays only the winner Achievement certificate (no duplicate Participation cert)
        User.objects.create_user(
            username='Priya_20C150',
            email='priya@student.tce.edu',
            password='Password123!',
        )
        self.client.login(username='Priya_20C150', password='Password123!')
        dash_res = self.client.get(reverse('dashboard'))
        self.assertContains(dash_res, 'Achievement PDF')
        self.assertContains(dash_res, '1st Place')
        self.assertContains(dash_res, 'TCE-ACH-2026-PRIYA1')
        self.assertNotContains(dash_res, 'Participation PDF')
        self.assertNotContains(dash_res, 'TCE-CC-2026-PRIYA1')

        # Direct download without query param serves winner's Achievement PDF
        dl_res = self.client.get(
            reverse('download_certificate_by_id', args=[self.eligible_reg.id])
        )
        self.assertEqual(dl_res.status_code, 200)
        self.assertEqual(dl_res.get('Content-Type'), 'application/pdf')
        self.assertIn('Certificate of Achievement', PdfReader(io.BytesIO(dl_res.content)).pages[0].extract_text())

        # Verify endpoint displays Achievement badge and rank
        verify_res = self.client.get(reverse('verify_certificate', args=['TCE-ACH-2026-PRIYA1']))
        self.assertEqual(verify_res.status_code, 200)
        self.assertContains(verify_res, 'OFFICIAL CERTIFICATE VERIFIED')
        self.assertContains(verify_res, '1st Place')
        self.assertContains(verify_res, 'Achievement Certificate')

        # Cleanup reference
        non_winner.delete()


class OrganizerCSVExportSecurityTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='staff_organizer',
            email='organizer@tce.edu',
            password='StaffPassword123!',
            is_staff=True
        )
        self.normal_user = User.objects.create_user(
            username='student_user',
            email='student@student.tce.edu',
            password='StudentPassword123!'
        )
        Registration.objects.create(
            Name='=cmd|/c calc!A0',  # Formula injection payload
            Reg_No='20C199',
            Email_id='test@student.tce.edu',
            Event_Name='Ctrl-Alt-Code'
        )

    def test_unauthorized_user_cannot_export_csv(self):
        """Non-staff user cannot access export endpoint."""
        self.client.login(username='student_user', password='StudentPassword123!')
        response = self.client.get(reverse('export_registrations_csv'))
        # Should redirect to admin login
        self.assertEqual(response.status_code, 302)

    def test_formula_injection_sanitization_in_csv(self):
        """Verify formula characters (=, +, -, @) are sanitized with leading quote."""
        self.client.login(username='staff_organizer', password='StaffPassword123!')
        response = self.client.get(reverse('export_registrations_csv'))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        # Payload '=cmd...' must be prepended with a quote
        self.assertIn("'=cmd|/c calc!A0", content)


class ForumIntegrationTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='STUDENT_CODER',
            email='coder@student.tce.edu',
            password='Password123!'
        )

    def test_forum_index_accessible(self):
        """Verify forum index route loads successfully."""
        self.client.login(username='STUDENT_CODER', password='Password123!')
        response = self.client.get('/forum/')
        self.assertEqual(response.status_code, 200)

    def test_forum_and_post_persistence(self):
        """Verify forum category, topic, and post can be created and persisted."""
        from machina.apps.forum.models import Forum
        from machina.apps.forum_conversation.models import Topic, Post

        category = Forum.objects.create(name='Technical Discussions', type=Forum.FORUM_CAT)
        forum = Forum.objects.create(name='Algorithms & DSA', type=Forum.FORUM_POST, parent=category)
        topic = Topic.objects.create(
            forum=forum,
            poster=self.user,
            subject='How to solve 2-Sum in O(N)?',
            type=Topic.TOPIC_POST,
            status=Topic.TOPIC_UNLOCKED
        )
        post = Post.objects.create(
            topic=topic,
            poster=self.user,
            subject='How to solve 2-Sum in O(N)?',
            content='Use a hash map to store complements!'
        )

        self.assertEqual(Forum.objects.count(), 2)
        self.assertEqual(Topic.objects.count(), 1)
        self.assertEqual(Post.objects.count(), 1)
        self.assertEqual(post.poster, self.user)
        self.assertEqual(post.subject, 'How to solve 2-Sum in O(N)?')
