// Copyright (c) 2026, Akwad and contributors
// For license information, please see license.txt

frappe.ui.form.on('Donation', {
	refresh(frm) {
		// Daily is no longer offered; it stays in the options only so older donations that have it still save
		if (frm.doc.donation_frequency !== 'Daily') {
			const options = frm.get_field('donation_frequency').df.options.split('\n');
			frm.set_df_property('donation_frequency', 'options', options.filter((o) => o !== 'Daily'));
		}

		// The answer to the charge request was lost: an admin links the payment found in Dibsy
		if (
			!frm.is_new() &&
			frm.doc.recurring_donation &&
			frm.doc.payment_status === 'Pending' &&
			!frm.doc.gateway_transaction_id &&
			frappe.user.has_role('System Manager')
		) {
			frm.add_custom_button(__('Link Dibsy payment'), () => {
				frappe.prompt(
					{ fieldname: 'payment_id', fieldtype: 'Data', label: __('Dibsy Payment ID'), reqd: 1 },
					({ payment_id }) => {
						frappe
							.call({
								method: 'afif.dibsy.link_payment',
								args: { donation: frm.doc.name, payment_id },
								freeze: true,
							})
							.then(({ message }) => {
								frappe.show_alert({ message, indicator: 'green' });
								frm.reload_doc();
							});
					},
					__('Link Dibsy payment'),
					__('Link'),
				);
			});
		}
	},
});
