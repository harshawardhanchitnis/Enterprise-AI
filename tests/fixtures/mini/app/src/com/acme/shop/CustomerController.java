package com.acme.shop;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/customers")
class CustomerController {

	private final CustomerRepository customers;

	CustomerController(CustomerRepository customers) {
		this.customers = customers;
	}

	@GetMapping("/{id}")
	public Customer get(@PathVariable Long id) {
		return this.customers.findById(id).orElseThrow();
	}

	@PostMapping
	public Customer create(Customer customer) {
		return customers.save(customer);
	}

	@GetMapping({ "/phone/{id}", "/contact/{id}" })
	public String phone(@PathVariable Long id) {
		Customer c = get(id);
		return c.getPhone();
	}

}
