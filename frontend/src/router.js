import { createRouter, createWebHistory } from 'vue-router'
import { getSafeRedirect } from '@/utils/safeRedirect'

function getSessionUser() {
  const cookies = new URLSearchParams(document.cookie.split('; ').join('&'))
  const user = cookies.get('user_id')
  return user && user !== 'Guest' ? user : null
}

const routes = [
  {
    path: '/signin',
    component: () => import('@/layouts/AuthLayout.vue'),
    children: [
      {
        path: '',
        name: 'Login',
        component: () => import('@/pages/Login.vue'),
        meta: { public: true },
      },
    ],
  },

  {
    path: '/register',
    component: () => import('@/layouts/AuthLayout.vue'),
    children: [
      {
        path: '',
        name: 'Register',
        component: () => import('@/pages/Register.vue'),
        meta: { public: true },
      },
    ],
  },

  {
    path: '/forgot-password',
    component: () => import('@/layouts/AuthLayout.vue'),
    children: [
      {
        path: '',
        name: 'ResetPassword',
        component: () => import('@/pages/ResetPassword.vue'),
        meta: { public: true },
      },
    ],
  },

  {
    path: '/donate',
    component: () => import('@/layouts/DefaultLayout.vue'),
    children: [
      {
        path: '',
        name: 'Donate',
        component: () => import('@/pages/DonateHome.vue'),
        meta: { public: true },
      },
      {
        // Links shared before projects had slugs; the page redirects to /donate?project=<slug>
        path: 'project/:name',
        name: 'DonationProjectLegacy',
        component: () => import('@/pages/DonationProjectDetail.vue'),
        meta: { public: true },
      },
      {
        path: 'form',
        name: 'DonationCheckout',
        component: () => import('@/components/donation/DonationForm.vue'),
        meta: { public: true },
      },
      {
        path: 'success',
        name: 'DonationSuccess',
        component: () => import('@/pages/DonationSuccess.vue'),
        meta: { public: true },
      },
    ],
  },

  {
    // The donor's link from reminders and receipts; no layout, so no analytics sees the token
    path: '/recurring/:token',
    name: 'RecurringDonation',
    component: () => import('@/pages/RecurringDonation.vue'),
    meta: { public: true },
  },

  {
    path: '/',
    component: () => import('@/layouts/DashboardLayout.vue'),
    meta: { requiresAuth: true },
    children: [
      {
        path: '',
        redirect: '/beneficiary-profile',
      },
      {
        path: 'beneficiary-profile',
        name: 'Home',
        component: () => import('@/pages/Home.vue'),
      },
      {
        path: 'request',
        name: 'Request',
        component: () => import('@/pages/Request.vue'),
      },
      {
        path: 'scholarship',
        name: 'Scholarship',
        component: () => import('@/pages/Scholarship.vue'),
      },
      {
        path: 'account',
        name: 'Account',
        component: () => import('@/pages/Account.vue'),
      },
    ],
  },
]

const router = createRouter({
  history: createWebHistory('/'),
  routes,
})

router.beforeEach((to, from, next) => {
  const isLoggedIn = !!getSessionUser()

  if (to.meta.requiresAuth && !isLoggedIn) {
    next({ name: 'Login', query: { redirect: to.fullPath } })
  } else if ((to.name === 'Login' || to.name === 'Register' || to.name === 'ResetPassword') && isLoggedIn) {
    next(to.query.redirect ? getSafeRedirect(to.query.redirect) : { name: 'Home' })
  } else {
    next()
  }
})

export default router
