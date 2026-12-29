// Copyright (c) 2026, Akwad and contributors
// For license information, please see license.txt

frappe.ui.form.on('Recurring Donation', {
	refresh(frm) {
		if (frm.doc.status !== 'Active' || !frappe.user.has_role('System Manager')) return;

		frm.add_custom_button(__('Charge now'), () => {
			frappe.confirm(
				__('Charge {0} to the saved card now?', [format_currency(frm.doc.amount, frm.doc.currency)]),
				() => {
					frm.call({ doc: frm.doc, method: 'charge_now', freeze: true }).then(({ message }) => {
						if (message.checkout_url) {
							frappe.msgprint(
								__('The bank asked for 3-D Secure. The donor must complete it here: {0}', [
									`<a href="${message.checkout_url}" target="_blank" rel="noopener">${message.checkout_url}</a>`,
								]),
							);
						} else {
							frappe.show_alert({
								message: __('Charge {0}: {1}', [message.donation, message.status]),
								indicator: message.status === 'succeeded' ? 'green' : 'red',
							});
						}
						frm.reload_doc();
					});
				},
			);
		});
	},
});
